"""Constrain provider reads and execute individually reviewed integration actions."""

import asyncio
from dataclasses import replace

from execution.protocol import ExecutionError
from security.integration_vault import redact, variants

from . import browsing, github_delivery, public_discovery, research, secondary_discovery, sports, weather
from .research_destinations import DEDICATED_FIRST, CITATION_READ_SCOPE, LINKED_SOURCE_SCOPE, REDIRECT_SCOPE, adaptive_scope, recovery_scope, fallback_routes, wiki_endpoint
from .research_destinations import LINKED_SITE_SCOPE
from .net import NetworkDenied, host_of, public_resource_host
from .providers import ProviderRegistry
from .public_sources import research_document_reader
from .research_cache import SourceCache
from .research_plan import ResearchLimits, refinement, refinement_scope
from orchestration.web_intent import (
    linked_site_question, public_question_private, public_search_text, public_source_urls, redirects_allowed,
)
from .sdk import Capability, IntegrationError, SDK_VERSION, WriteNotSent, canonical, mutating_action, validate_value
from .state import IntegrationState

class IntegrationService:
    def __init__(self, store, vault, gateway, broker, *, capacity, transport=None, providers=None, research_limits=None):
        if transport is None:
            from .net import PublicHTTP
            transport = PublicHTTP()
        self.state = IntegrationState(store, vault, chat_web_available=callable(getattr(transport, "request", None)))
        self.gateway = gateway
        self.capacity = capacity
        self.broker = broker
        self.transport = transport
        self.providers = ProviderRegistry(providers)
        self.research_limits = research_limits or ResearchLimits()
        self.source_cache = SourceCache()
        self.research_slots = asyncio.Semaphore(self.research_limits.concurrency)
        self.slots = asyncio.Semaphore(2)
        self.chat_searches = set()
        self._chat_steps = {}

    def _capabilities(self, kind, provider):
        capabilities = dict(provider.capabilities)
        if kind == "web":
            retrieval = capabilities["fetch"].destinations
            search = capabilities.get("search")
            sources = ("Public HTTPS sources for this research request",) if provider.discover_sources else retrieval
            domains = tuple(dict.fromkeys([*sources, *(search.destinations if search else ())]))
            capabilities["research.run"] = Capability(
                "research.run", "Gather and save a cited research report", research.INPUT, research.OUTPUT,
                timeout=self.research_limits.timeout_seconds, max_bytes=96_000, destinations=domains,
                description="Send the approved public query to the configured search provider or read supplied URLs, then save a private document.",
            )
            if self.broker is not None:
                capabilities["browser.snapshot"] = Capability(
                    "browser.snapshot", "Inspect webpages in an isolated browser", browsing.INPUT, browsing.OUTPUT,
                    timeout=75, max_bytes=30_000, destinations=retrieval,
                    description="Retrieve approved public pages and replay them offline. Form interactions stay in the isolated browser.",
                )
        return capabilities

    def describe(self, profile):
        registered = profile["kind"] in self.providers.kinds
        capabilities = {}
        if registered:
            provider = self.providers.build(profile["kind"], profile["config"])
            capabilities = self._capabilities(profile["kind"], provider)
        return {key: profile[key] for key in ("id", "kind", "config", "revision", "updated_at")} | {
            "enabled": bool(profile["enabled"] and registered), "has_credential": bool(profile["credential_ref"]),
            "capabilities": [cap.describe() for cap in capabilities.values()],
        }

    def overview(self, project):
        return {"version": SDK_VERSION, "providers": list(self.providers.kinds),
                "features": {"browser": self.broker is not None, "research_pages": self.research_limits.pages,
                             **self.state.chat_search_policy(project)},
                "integrations": [self.describe(item) for item in self.state.list(project)],
                "approvals": self.state.approvals(project)}

    def install(self, project, key, kind, config, actor):
        canonical(config, max_bytes=48_000)
        self.providers.build(kind, config)
        return self.describe(self.state.install(project, key, kind, config, actor))

    def configure(self, project, key, config, actor):
        existing = self.state.get(project, key)
        canonical(config, max_bytes=48_000)
        self.providers.build(existing["kind"], config)
        return self.describe(self.state.configure(project, key, config, actor, epoch=existing["epoch"]))

    def enable(self, project, key, enabled, actor):
        if enabled and self.state.get(project, key)["kind"] not in self.providers.kinds:
            raise IntegrationError("capability_denied", "The host integration adapter is unavailable")
        return self.describe(self.state.enable(project, key, enabled, actor))

    def rotate(self, project, key, secret, actor):
        return self.describe(self.state.rotate(project, key, secret, actor))

    def _scope_action(self, provider, capability, arguments, *, builtin=False, expanded=True,
                      follow_links=True, one_use=True, adaptive_grant=False, secondary_grant=False, public_index=False,
                      subject_hint=None):
        if capability.name == "research.run" and arguments.get("sources"):
            urls = arguments["sources"]
        elif capability.name == "research.run":
            question = arguments["query"]
            if public_question_private(question):
                raise IntegrationError("private_query", "Use only public research terms intended for the search provider")
            primary = public_search_text(question)
            search_targets = provider.approval_targets("search", {"query": primary})
            if primary != question:
                search_targets += (f"Primary search: {primary}",)
            adaptive = arguments.get("adaptive", False)
            extended = adaptive and (one_use or adaptive_grant)
            if (one_use or extended) and self.research_limits.retries and (second := refinement(question, adaptive=adaptive)):
                search_targets += (refinement_scope(second),)
            if provider.discover_sources:
                place = weather.location(provider, arguments["query"])
                limit = arguments.get("limit", 3)
                search_pages = self.research_limits.pages if extended else limit
                destinations = (*search_targets, f"GET up to {search_pages} public HTTPS URLs from search results")
                description = "Send this query to the search provider and read public pages selected from its results."
                if place:
                    destinations += (f"GET {weather.geocoding_url(*place)}", f"GET {weather.FORECAST}", DEDICATED_FIRST)
                    description = "Check the city and its current weather with Open-Meteo first. If unavailable, search the listed providers."
                if builtin and (club := sports.selection(arguments["query"])):
                    destinations += (f"GET {club.url}", DEDICATED_FIRST)
                    description = "Check the club’s public ESPN schedule first. If unavailable, search the listed providers."
                if builtin and expanded:
                    official, language = fallback_routes(provider, arguments["query"])
                    if (public_index and extended and not one_use and not official and not place
                            and not sports.selection(question)):
                        destinations += public_discovery.scope(question)
                    if official:
                        destinations += tuple(f"GET {url}" for url in official[:limit])
                        condition = "their evidence is insufficient" if extended else "they are unavailable"
                        description = f"Read the listed official sources first. If {condition}, send the query to the search provider and read results."
                    elif language:
                        endpoint = wiki_endpoint(language)
                        destinations += (f"GET {endpoint}", f"GET up to {min(limit, 10)} Wikipedia articles from that search")
                        description += " If those pages are unavailable, search Wikipedia using public keywords and read matching articles."
            else:
                allowed = provider.capabilities["fetch"].destinations
                destinations = tuple(dict.fromkeys([*search_targets, *allowed]))
                description = "Send the query to the search provider and read results on the listed source hosts."
            if builtin and provider.discover_sources and (one_use or secondary_grant) and adaptive:
                query_text = secondary_discovery.search_query(primary)
                destinations += (f"GET {secondary_discovery.SEARCH_ENDPOINT}", secondary_discovery.query_scope(query_text), REDIRECT_SCOPE)
                if any(d.startswith("GET https://") and d.endswith(".wikipedia.org/w/api.php") for d in destinations):
                    wider = public_index and extended and not one_use
                    subject = (secondary_discovery.article_span(primary, subject_hint) if wider else None)
                    subject = subject or public_discovery.article_terms(primary, wider=wider)
                    destinations += (secondary_discovery.wiki_query_scope(subject),)
                    if follow_links:
                        destinations += (CITATION_READ_SCOPE,)
                        if self.research_limits.recovery_reads:
                            destinations += (recovery_scope(self.research_limits.recovery_reads),)
                description += " To find independent publishers, send the displayed query to Mwmbl and read results within the same budget."
            if extended:
                destinations += (adaptive_scope(self.research_limits.pages),)
                description += " If evidence is incomplete, continue searching within the approved total."
            if follow_links:
                destinations += (LINKED_SOURCE_SCOPE,)
                description += " When more evidence is needed, follow relevant links within the listed scope."
            return replace(capability, effect="external_communication", destinations=destinations, description=description)
        elif capability.name == "browser.snapshot":
            browsing.browser_check(arguments)
            urls = [arguments["url"], *arguments.get("additional_urls", [])]
        else:
            review = getattr(provider, "approval_targets", None)
            if review is not None:
                return replace(capability, destinations=review(capability.name, arguments))
            return capability
        allowed = provider.capabilities["fetch"].destinations
        try:
            validator = public_resource_host if capability.name == "research.run" else host_of
            destinations = {validator(url) for url in urls}
        except NetworkDenied as error:
            raise IntegrationError("destination_denied", "Use approved public HTTPS destinations") from error
        dynamic = capability.name == "research.run" and provider.discover_sources
        if not dynamic and not destinations.issubset(allowed):
            raise IntegrationError("destination_denied", "Use approved public HTTPS destinations")
        return replace(capability, destinations=tuple(dict.fromkeys(urls)))

    def request(self, project, integration, name, arguments, actor, *, idempotency_key=None, chat_run_id=None):
        profile, _, _, capability = self._configured_action(project, integration, name, arguments)
        return self.state.request(profile, capability, arguments, actor, idempotency_key=idempotency_key, chat_run_id=chat_run_id)

    async def start_chat_research(self, selected, arguments, actor, run_id, *, policy, subject=None):
        """Run ordinary built-in searches directly. Other web actions keep their review boundary."""
        project = selected["project"]
        profile, provider, base = self._available_action(project, selected["id"], "research.run", arguments)
        if profile["epoch"] != selected["epoch"] or profile["revision"] != selected["revision"]:
            raise IntegrationError("research_invalidated", "The project web profile changed during planning")
        builtin = self.state.builtin_chat_web(profile)
        sources, query = arguments["sources"], arguments["query"]
        direct_links = (builtin and bool(sources) and policy["pasted_sources"] and sources == public_source_urls(query)
                        and not public_question_private(query))
        if not builtin or (sources and not direct_links):
            scope = self._scope_action(provider, base, arguments, builtin=builtin)
            return self.state.request(profile, scope, arguments, actor, chat_run_id=run_id)

        if not policy["automatic_chat_search"]:
            raise IntegrationError("research_disabled", "Web search is off for this project.")
        if direct_links:
            scope = self._scope_action(provider, base, arguments, builtin=True)
            if redirects_allowed(query):
                scope = replace(scope, destinations=(*scope.destinations, REDIRECT_SCOPE))
            if policy["linked_sites"] and linked_site_question(query):
                scope = replace(scope, destinations=(*scope.destinations, LINKED_SITE_SCOPE))
        else:
            # Older, narrower scopes may never expand through a retry or a large model estimate.
            if not policy["adaptive_research"]:
                arguments = dict(arguments, limit=min(3, arguments["limit"]))
            scope = self._scope_action(
                provider, base, arguments, builtin=True, one_use=False,
                expanded=policy["expanded_discovery"], follow_links=policy["follow_links"],
                adaptive_grant=policy["adaptive_research"], secondary_grant=policy["secondary_search"],
                public_index=policy["public_index"], subject_hint=subject,
            )
            if not redirects_allowed(query):
                scope = replace(scope, destinations=tuple(item for item in scope.destinations if item != REDIRECT_SCOPE))

        if self.slots.locked():
            raise IntegrationError("busy", "The integration worker pool is busy")
        await self.slots.acquire()
        try:
            item = self.state.start_chat_search(profile, scope, arguments, actor, run_id, policy=policy, subject=subject)
            job = asyncio.create_task(self._execute(item, profile, None, actor, direct=True))
        except BaseException:
            self.slots.release()
            raise
        self.chat_searches.add(job)
        job.add_done_callback(self.chat_searches.discard)
        job.add_done_callback(lambda _: self.slots.release())
        return item

    async def chat_step(self, project, run_id, operation):
        """Own only the cancellable work, never the caller's HTTP request."""
        key = (project, run_id)
        task = asyncio.create_task(operation)
        self._chat_steps[key] = task
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            raise IntegrationError("chat_cancelled", "Chat stopped. Requests already sent cannot be recalled.") from None
        finally:
            self._chat_steps.pop(key, None)

    async def stop_chat_research(self, project, run_id):
        task = self._chat_steps.get((project, run_id))
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait((task,))

    async def close(self):
        jobs = tuple(self.chat_searches)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    def prepare_pull_request(self, project, integration, issue, base, head, comparison, actor):
        profile = self.state.get(project, integration)
        if not profile["enabled"] or profile["kind"] != "github" or not profile["config"].get("write"):
            raise IntegrationError("capability_denied", "Choose a project GitHub integration approved for draft pull requests")
        issue = self.state.completed_read(profile, issue, "issue.inspect")
        target = self.state.completed_read(profile, base, "branch.inspect")
        feature = self.state.completed_read(profile, head, "branch.inspect")
        changes = self.state.completed_read(profile, comparison, "compare.inspect")
        if (issue["state"] != "open" or target["name"] != profile["config"].get("base_branch", "main")
                or not feature["name"].startswith("relay/") or target["sha"] == feature["sha"]
                or (target["sha"], feature["sha"]) != (changes["base"], changes["head"])):
            raise IntegrationError("conflict", "Review the open issue and the same exact base, branch and comparison")
        title = f"Review #{issue['number']}: {' '.join(issue['title'].split())}"[:240]
        lines = [f"Related issue #{issue['number']}", "", f"Changes from `{target['sha']}` to `{feature['sha']}`", ""]
        lines.extend(f"- `{f['path']}` (+{f['additions']}, -{f['deletions']})" for f in changes["files"])
        args = {"branch": feature["name"].removeprefix("relay/"), "head_sha": feature["sha"],
                "base_sha": target["sha"], "title": title, "body": "\n".join(lines)}
        provider = self.providers.build("github", profile["config"])
        capability = provider.capabilities["pull.create_pinned"]
        validate_value(capability.input_schema, args)
        reviewed = self._scope_action(provider, capability, args)
        return self.state.request(profile, reviewed, args, actor)

    def _delivery_profile(self, project, integration):
        profile = self.state.get(project, integration)
        if not profile["enabled"] or profile["kind"] != "github" or not profile["config"].get("checkout_source"):
            raise IntegrationError("capability_denied", "Choose an enabled GitHub profile bound to the checkout source")
        return profile, self.providers.build("github", profile["config"])

    async def _delivery_export(self, project, provider, pins, branch):
        if self.broker is None:
            raise IntegrationError("capability_denied", "Verified delivery requires the project's checkout broker")
        export = await self.broker.call(project, "checkout.export_adopted", pins)
        return github_delivery.manifest(provider, pins, branch, export)

    def _prepared(self, profile, provider, name, args, actor):
        capability = provider.capabilities[name]
        validate_value(capability.input_schema, args)
        return self.state.request(profile, self._scope_action(provider, capability, args), args, actor)

    async def prepare_delivery(self, project, integration, branch, pins, actor):
        profile, provider = self._delivery_profile(project, integration)
        args, files = await self._delivery_export(project, provider, pins, branch)
        self._scoped_credential(profile, files)
        return self._prepared(profile, provider, github_delivery.PUBLISH, args, actor)

    def prepare_delivery_draft(self, project, integration, receipt, title, body, actor):
        profile, provider = self._delivery_profile(project, integration)
        item = self.state.bound_receipt(profile, receipt)
        if item["capability"] not in {github_delivery.PUBLISH, github_delivery.INSPECT_BRANCH} or item["status"] != "completed":
            raise IntegrationError("conflict", "A confirmed GitHub delivery or branch observation is required")
        result = item["result"]
        args = {k: result[k] for k in ("branch", "head_sha", "base_sha")}
        return self._prepared(profile, provider, "pull.create_pinned", {**args, "title": title, "body": body,
                               "delivery_receipt": receipt}, actor)

    def reconcile_delivery(self, project, integration, receipt, actor):
        profile, provider = self._delivery_profile(project, integration)
        item = self.state.bound_receipt(profile, receipt)
        names = {github_delivery.PUBLISH: github_delivery.INSPECT_BRANCH, "pull.create_pinned": github_delivery.INSPECT_PULL}
        if item["capability"] not in names or item["status"] not in {"uncertain", "interrupted", "completed"}:
            raise IntegrationError("conflict", "Choose an interrupted, uncertain or completed delivery or pinned draft")
        args = {k: v for k, v in item["arguments"].items() if k != "delivery_receipt"}
        return self._prepared(profile, provider, names[item["capability"]], {**args, "receipt": receipt}, actor)

    def _available_action(self, project, integration, name, arguments):
        profile = self.state.get(project, integration)
        if profile["kind"] == "github" and (name in github_delivery.PREPARED or
                (name == "pull.create_pinned" and "delivery_receipt" in arguments)):
            raise IntegrationError("capability_denied", "Prepare this action from verified broker pins or a stored receipt")
        if not profile["enabled"]:
            raise IntegrationError("disabled", "The integration is disabled")
        provider = self.providers.build(profile["kind"], profile["config"])
        capability = self._capabilities(profile["kind"], provider).get(name)
        if capability is None:
            raise IntegrationError("capability_denied", "Capability is not granted to this integration")
        validate_value(capability.input_schema, arguments)
        return profile, provider, capability

    def _configured_action(self, project, integration, name, arguments):
        profile, provider, capability = self._available_action(project, integration, name, arguments)
        return profile, provider, capability, self._scope_action(
            provider, capability, arguments, builtin=self.state.builtin_chat_web(profile))

    @staticmethod
    def _automation_scope(profile, reviewed, *, unattended):
        if unattended and (profile["kind"] not in {"github", "http", "infrastructure"} or reviewed.effect != "read"):
            raise IntegrationError("approval_required", "This operation needs a separate one-use approval")
        return {"integration": profile["id"], "revision": profile["revision"], "epoch": profile["epoch"],
                "capability": reviewed.name, "effect": reviewed.effect, "destinations": list(reviewed.destinations)}

    def _scoped_credential(self, profile, arguments):
        secret = None
        if profile["credential_ref"]:
            try:
                secret = self.state.vault.get(profile["credential_ref"])
            except (OSError, ValueError) as error:
                raise IntegrationError("credential_unavailable", "The integration credential is unavailable") from error
        if redact(arguments, variants(secret)) != arguments:
            raise IntegrationError("sensitive_input", "Use the credential store for credentials")
        return secret

    def automation_scope(self, project, integration, name, arguments, *, unattended):
        profile, _, _, reviewed = self._configured_action(project, integration, name, arguments)
        self._scoped_credential(profile, arguments)
        return self._automation_scope(profile, reviewed, unattended=unattended)

    def _fetch_scope(self, profile, reviewed, url):
        if (profile["kind"] != "web" or reviewed.name != "fetch" or reviewed.effect != "read"
                or profile["credential_ref"] or "?" in url or reviewed.destinations != (f"GET {url}",)):
            raise IntegrationError("capability_denied", "Scheduled research requires a credential-free exact public source")
        return self._automation_scope(profile, reviewed, unattended=False)

    def automation_fetch_scope(self, project, integration, url):
        profile, _, _, reviewed = self._configured_action(project, integration, "fetch", {"url": url})
        return self._fetch_scope(profile, reviewed, url)

    def automation_issue_scope(self, project, integration):
        profile, _, _, reviewed = self._configured_action(project, integration, "issues.list", {})
        if profile["kind"] != "github":
            raise IntegrationError("capability_denied", "Choose an approved GitHub repository")
        self._scoped_credential(profile, {})
        return profile["config"]["repository"], self._automation_scope(profile, reviewed, unattended=True)

    async def automation_fetch(self, project, integration, url, scope):
        return await self._scheduled_read(project, integration, "fetch", {"url": url}, scope, source_fetch=True)

    def automation_request(self, project, integration, name, arguments, scope, *, idempotency_key=None):
        profile, _, _, reviewed = self._configured_action(project, integration, name, arguments)
        if self._automation_scope(profile, reviewed, unattended=False) != scope:
            raise IntegrationError("scope_changed", "The approved integration scope has changed")
        return self.state.request(profile, reviewed, arguments, "automation", idempotency_key=idempotency_key)

    async def automation_read(self, project, integration, name, arguments, scope):
        return await self._scheduled_read(project, integration, name, arguments, scope, source_fetch=False)

    async def _scheduled_read(self, project, integration, name, arguments, scope, *, source_fetch):
        try:
            await asyncio.wait_for(self.slots.acquire(), timeout=2)
        except TimeoutError as error:
            raise IntegrationError("busy", "The integration worker pool is busy") from error
        try:
            profile, provider, capability, reviewed = self._configured_action(project, integration, name, arguments)
            current = (self._fetch_scope(profile, reviewed, arguments["url"]) if source_fetch
                       else self._automation_scope(profile, reviewed, unattended=True))
            if current != scope:
                raise IntegrationError("scope_changed", "The approved integration scope has changed")
            secret = None if source_fetch else self._scoped_credential(profile, arguments)
            try:
                async with asyncio.timeout(capability.timeout):
                    outcome = await provider.invoke(name, arguments, credential=secret, transport=self.transport)
            except TimeoutError as error:
                raise IntegrationError("timeout", "The approved integration read reached its deadline") from error
            validate_value(capability.output_schema, outcome)
            sanitized = redact(outcome, variants(secret))
            canonical(sanitized, max_bytes=capability.max_bytes)
            return sanitized
        finally:
            self.slots.release()

    async def _acquire_slot(self):
        try:
            await asyncio.wait_for(self.slots.acquire(), timeout=2)
        except TimeoutError as error:
            raise IntegrationError("busy", "The integration worker pool is busy") from error

    async def decide(self, project, key, approve, actor, *, acknowledge_branch_race=False):
        await self._acquire_slot()
        try:
            item, profile, secret = self.state.claim(project, key, approve, actor,
                                                   acknowledge_branch_race=acknowledge_branch_race)
            if profile is None:
                return item
            return await self._execute(item, profile, secret, actor)
        finally:
            self.slots.release()

    async def _execute(self, item, profile, secret, actor, *, direct=False):
        project, key = item["project"], item["id"]
        finish = self.state.finish_chat_search if direct else self.state.finish
        issued = False
        mutation = mutating_action(profile["kind"], item["capability"], item["effect"])
        try:
            provider = self.providers.build(profile["kind"], profile["config"])
            capability = self._capabilities(profile["kind"], provider).get(item["capability"])
            if capability is None:
                raise IntegrationError("capability_denied", "The capability is no longer registered")
            validate_value(capability.input_schema, item["arguments"])
            private = variants(secret)
            async with asyncio.timeout(capability.timeout) as deadline:
                if capability.name == "research.run":
                    chat = self.state.chat_research_run(project, key)
                    if direct and chat is None:
                        raise IntegrationError("chat_cancelled", "Chat stopped before research started")
                    limits = self.research_limits
                    if chat is not None:
                        if chat["status"] != "running":
                            raise IntegrationError("chat_cancelled", "Chat stopped before research started")
                        remaining = min(limits.model_tokens, chat["remaining_tokens"])
                        limits = replace(limits, model_tokens=max(1, remaining),
                                         model_calls=limits.model_calls if remaining > 0 else 0)

                    def activity(stage, host=None):
                        # A transport may return its completed response after being cancelled.
                        # No later source or synthesis step may start in that task.
                        if asyncio.current_task().cancelling():
                            raise asyncio.CancelledError
                        if chat is not None and (host is None or redact(host, private) == host):
                            self.state.research_activity(project, key, stage, host)

                    def model_event(kind, detail):
                        self.state.research_event(project, key, kind, redact(detail, private))

                    provider.document_reader = research_document_reader(self.broker, project)
                    async def gather_sources():
                        async with self.research_slots:
                            return await research.run(
                                provider, item["arguments"], credential=secret, transport=self.transport,
                                private=private, gateway=self.gateway, activity=activity,
                                approved_destinations=item["destinations"], limits=limits,
                                chat_request=chat is not None, strength=chat["strength"] if chat else None,
                                emit=model_event if chat else None,
                                source_cache=self.source_cache, expires_at=deadline.when(),
                                cache_scope=(project, profile["id"], profile["epoch"], profile["revision"]),
                                subject=item.get("subject"),
                            )
                    with self.capacity.foreground_activity():
                        result, chat_answer = (await self.chat_step(project, key, gather_sources()) if chat is not None
                                               else await gather_sources())
                elif profile["kind"] == "github" and capability.name == github_delivery.PUBLISH:
                    args = item["arguments"]
                    pins = {k: args[k] for k in github_delivery.PINS}
                    reviewed, files = await self._delivery_export(project, provider, pins, args["branch"])
                    if reviewed != args:
                        raise IntegrationError("conflict", "The adopted tree changed after approval was prepared")
                    self._scoped_credential(profile, files)
                    issued = True
                    result = await github_delivery.publish(provider, args, files, credential=secret, transport=self.transport)
                elif capability.name == "browser.snapshot":
                    result = await browsing.run(provider, item["arguments"], transport=self.transport,
                                                broker=self.broker, project=project)
                else:
                    issued = mutation
                    result = await provider.invoke(capability.name, item["arguments"], credential=secret,
                                                   transport=self.transport)
            validate_value(capability.output_schema, result)
            result = redact(result, private)
            canonical(result, max_bytes=capability.max_bytes)
            if capability.name == "research.run":
                return finish(item, actor, result=result, note=result, chat_answer=redact(chat_answer, private))
            if capability.name == "browser.snapshot" and result["observation"].get("passed") is not True:
                return finish(item, actor, result=result, error={
                    "code": "browser_verification_failed", "message": "The isolated browser checks did not pass",
                })
            return finish(item, actor, result=result)
        except asyncio.CancelledError:
            finish(item, actor, uncertain=issued,
                              error={"code": "interrupted", "message": "Execution was interrupted"})
            raise
        except Exception as error:
            if isinstance(error, TimeoutError):
                detail = {"code": "timeout", "message": "Integration action reached its deadline"}
            elif isinstance(error, (IntegrationError, ExecutionError)):
                detail = redact({"code": error.code, "message": str(error)}, variants(secret))
            else:
                detail = {"code": "execution_failed", "message": "Integration action failed"}
            if isinstance(error, IntegrationError) and hasattr(error, "research_trace"):
                detail["trace"] = error.research_trace
            uncertain = issued and not isinstance(error, WriteNotSent)
            if mutation:
                detail["dispatch"] = "unknown" if uncertain else "not_sent"
            return finish(item, actor, error=detail, uncertain=uncertain)
