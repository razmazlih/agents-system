"""Check the observed three-file publication, including its revision-bound storage origin."""

import json
import re
from hashlib import sha256
from urllib.parse import urlsplit

import httpx

from scripts import accept_website as website


def project_preview_scope(project, conversation, run_id, run, events, builds, *, prior=None):
    """Pin the origin to the admitted writer and committed version, independently of the publisher."""
    need = website.need
    routes = [event["detail"] for event in events if event["kind"] == "delivery.route"]
    need(project != "default" and run.get("project") == project and run.get("conversation") == conversation
         and run.get("id") == run_id and run.get("status") == "completed" and run.get("strategy") == "engineering"
         and len(routes) == 1 and routes[0] == run.get("delivery_route")
         and routes[0].get("mode") == "engineering", "preview_run_identity")
    route = routes[0]
    scope = route.get("project_scope")
    need(isinstance(scope, str) and re.fullmatch("[a-f0-9]{32}", scope) and scope != conversation
         and (prior is None or scope == prior), "preview_project_scope")
    result = run["result"]
    artifact, evidence = result["delivery"], result["engineering"]
    need(builds and result.get("simulated") is False and (result.get("verification") or {}).get("status") == "passed"
         and artifact["parent_revision"] == (route.get("base") or {}).get("revision")
         and artifact["revision"] == evidence["revision"]
         and artifact["source_sha256"] == evidence["source_sha256"]
         and artifact["sha256"] == evidence["archive_sha256"]
         and all(builds[0][key] == artifact[key] for key in
                 ("revision", "parent_revision", "source_sha256", "sha256")), "preview_project_revision")
    return scope


async def fetch_static_preview(delivery, observed, project, conversation):
    """Choose policy from the disposable publisher's receipt, never from the untrusted frame."""
    need = website.need
    need(observed is not None, "expense_publication_missing")
    issued, storage, scope, service = observed
    need(not service and type(storage) is bool, "expense_requires_static_preview")
    need(re.fullmatch(r"[0-9a-f]{32}", delivery.get("revision") or "")
         and delivery["revision"] != delivery.get("parent_revision"), "expense_revision_identity")
    if not storage:
        need(scope is None, "unexpected_storage_scope")
        files, _ = await website.fetch_delivery(delivery, issued)
        return files, None
    binding = json.dumps([project, conversation, delivery["revision"]], separators=(",", ":"), ensure_ascii=True)
    expected = sha256(binding.encode("ascii")).hexdigest()
    need(scope == expected and issued == delivery["download_url"], "expense_publication_binding")
    port = urlsplit(issued).port
    origin = f"http://127.0.0.1:{port}"
    match = re.fullmatch(re.escape(origin) + r"/d/([A-Za-z0-9_-]{43})/project\.zip", issued)
    need(port and match, "issued_local_delivery")
    token = match[1]
    preview = origin + "/p/" + token + "/"
    need(preview == delivery["preview_url"], "preview_origin")
    host = f"{sha256(expected.encode('ascii')).hexdigest()[:52]}.localhost:{port}"
    prefix = f"/{token}/content/"
    allowed = f"http://{host}{prefix}"
    frame = f'<iframe title="Generated project preview" sandbox="allow-scripts allow-same-origin" src="{allowed}index.html">'
    expected_wrapper = ('<!doctype html><html lang="en"><meta charset="utf-8">'
                        '<meta name="viewport" content="width=device-width, initial-scale=1">'
                        '<title>Relay local preview</title><style>body{margin:0}iframe{display:block;'
                        'width:100%;height:100dvh;border:0}</style>' + frame + '</iframe></html>')
    wrapper_policy = ("default-src 'none'; style-src 'unsafe-inline'; "
                      f"frame-src {allowed}; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
    content_policy = (
        "default-src 'none'; sandbox allow-scripts allow-same-origin; "
        f"script-src 'unsafe-inline' {allowed}; style-src 'unsafe-inline' {allowed}; "
        f"img-src {allowed} data:; font-src {allowed}; frame-ancestors {origin}; "
        "base-uri 'none'; form-action 'none'; connect-src 'none'; worker-src 'none'")
    # All traffic goes to the already observed listener. Do not resolve a host
    # or follow a URL extracted from any returned document or redirect.
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=6) as client:
        wrapper = await client.get(preview)
        need(wrapper.status_code == 200 and wrapper.headers.get("content-security-policy") == wrapper_policy
             and wrapper.headers.get("content-type") == "text/html; charset=utf-8"
             and wrapper.headers.get("referrer-policy") == "no-referrer"
             and wrapper.headers.get("x-content-type-options") == "nosniff"
             and wrapper.headers.get("cache-control") == "no-store" and "content-disposition" not in wrapper.headers
             and wrapper.content == expected_wrapper.encode(), "preview_isolation")
        archive = await client.get(issued)
        need(archive.status_code == 200, "archive_http_status")
        need(archive.headers.get("content-type") == "application/zip"
             and archive.headers.get("content-disposition") == "attachment; filename=relay-project.zip"
             and archive.headers.get("cache-control") == "no-store"
             and archive.headers.get("x-content-type-options") == "nosniff", "expense_archive_headers")
        files = website.delivered_files(archive.content, delivery)
        html = origin + prefix + "index.html"
        iframe = {"Host": host, "Sec-Fetch-Dest": "iframe"}
        other = ("A" if token[0] != "A" else "B") + token[1:]
        other_host = ("a" if host[0] != "a" else "b") + host[1:]
        for url, headers in (
                (html, {"Host": host}), (html, {"Sec-Fetch-Dest": "iframe"}),
                (html, {"Host": host, "Sec-Fetch-Dest": "document"}), (html, {**iframe, "Host": other_host}),
                (html, {**iframe, "Host": f"unknown.localhost:{port}"}),
                (origin + "/" + other + "/content/index.html", iframe), (issued, iframe),
                (preview + "content/index.html", {"Sec-Fetch-Dest": "iframe"})):
            need((await client.get(url, headers=headers)).status_code == 404, "expense_origin_escape")
        policies = {}
        for name, content in files.items():
            dest = {"index.html": "iframe", "styles.css": "style", "app.js": "script"}[name]
            response = await client.get(origin + prefix + name, headers={"Host": host, "Sec-Fetch-Dest": dest})
            need(response.status_code == 200 and response.content == content, "preview_archive_divergence")
            mime = {"index.html": "text/html", "styles.css": "text/css", "app.js": "text/javascript"}[name]
            policy = response.headers.get("content-security-policy")
            corp = "cross-origin" if name == "index.html" else "same-origin"
            need(policy == content_policy and response.headers.get("cross-origin-resource-policy") == corp
                 and response.headers.get("content-type") == mime + "; charset=utf-8"
                 and response.headers.get("x-content-type-options") == "nosniff"
                 and "content-disposition" not in response.headers and response.headers.get("cache-control") == "no-store"
                 and "access-control-allow-origin" not in response.headers, "delivered_document_policy")
            # Rebase only the two vetted origins for the independent OCI replay.
            policies[name] = {key: value.replace(allowed, "http://127.0.0.1:4173/").replace(origin, "http://127.0.0.1:4173")
                              for key, value in response.headers.items() if key in {
                                  "content-type", "content-security-policy", "cross-origin-resource-policy",
                                  "x-content-type-options"}}
    return files, policies
