"""Signed and encrypted offline backups of the shared namespace."""

import argparse
from hashlib import file_digest
import json
import os
import re
import sys
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from memory.postgres import KnowledgeDatabase, SharedDatabaseError, connection_options

KEY = r"[0-9A-Fa-f]{40,64}"
MAX_FILE = 2_100_000_000


def fingerprint(value):
    if not isinstance(value, str) or not re.fullmatch(KEY, value, re.ASCII):
        raise SharedDatabaseError("invalid_input")
    return value


def _tool(name, env):
    base = env.get("RELAY_CLUSTER_PG_BIN")
    path = str(Path(base) / name) if base and name != "gpg" else shutil.which(name)
    if not path or not Path(path).is_file():
        raise SharedDatabaseError("backup_tool_unavailable")
    return path


def _pg_env(url, env):
    from psycopg import Error
    from psycopg.conninfo import conninfo_to_dict
    options = connection_options(url, env)
    try:
        parameters = conninfo_to_dict(url, **options)
    except (Error, ValueError):
        raise SharedDatabaseError("invalid_configuration") from None
    names = {"host": "PGHOST", "port": "PGPORT", "dbname": "PGDATABASE", "user": "PGUSER",
             "password": "PGPASSWORD", "sslmode": "PGSSLMODE", "sslrootcert": "PGSSLROOTCERT",
             "ssl_min_protocol_version": "PGSSLMINPROTOCOLVERSION", "connect_timeout": "PGCONNECT_TIMEOUT"}
    safe = {key: os.environ[key] for key in ("PATH", "LANG", "DYLD_LIBRARY_PATH") if key in os.environ}
    return {**safe, **{names[key]: str(value) for key, value in parameters.items() if key in names}}


def _gpg(env, home):
    path = Path(home).absolute()
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise SharedDatabaseError("invalid_configuration")
    return [_tool("gpg", env), "--no-options", "--homedir", str(path), "--batch",
            "--no-tty", "--no-auto-key-retrieve", "--auto-key-locate", "local"]


def backup(url, env, target, *, recipient, signer, gpg_home):
    recipient, signer = fingerprint(recipient), fingerprint(signer)
    target = Path(target).absolute()
    if os.path.lexists(target):
        raise SharedDatabaseError("conflict")
    temp = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".relay-encrypted-", delete=False) as output:
            temp = Path(output.name)
            args = [_tool("pg_dump", env), "--format=custom", "--schema=relay_cluster", "--no-owner", "--no-privileges",
                    "--no-password", "--no-comments", "--no-security-labels", "--lock-wait-timeout=4000"]
            encrypted = [*_gpg(env, gpg_home), "--trust-model", "always", "--local-user", signer,
                         "--recipient", recipient, "--sign", "--encrypt"]
            with subprocess.Popen(args, env=_pg_env(url, env), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as dump:
                try:
                    result = subprocess.run(encrypted, stdin=dump.stdout, stdout=output, stderr=subprocess.DEVNULL,
                                            timeout=900, check=False)
                    dump.stdout.close()
                    if result.returncode or dump.wait(timeout=10):
                        raise SharedDatabaseError("backup_failed")
                finally:
                    if dump.poll() is None:
                        dump.kill()
            output.flush()
            os.fsync(output.fileno())
        with temp.open("rb") as stream:
            receipt = {"bytes": temp.stat().st_size, "sha256": file_digest(stream, "sha256").hexdigest()}
        if not 1 <= receipt["bytes"] <= MAX_FILE:
            raise SharedDatabaseError("backup_failed")
        # Atomic publication without replacing an existing archive.
        os.link(temp, target)
        return receipt
    except (OSError, subprocess.SubprocessError):
        raise SharedDatabaseError("backup_failed") from None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _trusted_archive(src, tmp, env, gpg_home, signer):
    options = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(src, options)
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > MAX_FILE:
            raise SharedDatabaseError("invalid_input")
        args = [*_gpg(env, gpg_home), "--max-output", str(MAX_FILE), "--status-fd", "2", "--decrypt"]
        with tmp.open("xb") as target:
            verify = subprocess.run(args, stdin=stream, stdout=target, stderr=subprocess.PIPE, timeout=900)
    signature_lines = (line.split() for line in verify.stderr.splitlines() if line.startswith(b"[GNUPG:] VALIDSIG "))
    believed = any(signer.upper().encode() in {parts[2].upper(), parts[-1].upper()} for parts in signature_lines)
    if verify.returncode or not believed:
        raise SharedDatabaseError("backup_signature_invalid")


def _verify_namespace(args, archive):
    def inventory(flags):
        output = subprocess.run([*args, *flags, "--list", str(archive)], capture_output=True,
                                timeout=20, check=True).stdout
        return {line.split(b";", 1)[0]: line for line in output.splitlines() if re.match(rb"^[0-9]+;", line)}

    full = inventory(())
    scoped = inventory(("--schema=relay_cluster",))
    root = {key for key, value in full.items() if re.match(rb"^[0-9]+; [0-9]+ [0-9]+ SCHEMA - relay_cluster ", value)}
    if len(root) != 1 or set(full) != set(scoped) | root:
        raise SharedDatabaseError("backup_scope_invalid")


def restore(url, env, archive, *, signer, gpg_home, apply=False):
    signer = fingerprint(signer)
    with KnowledgeDatabase(url, env).transaction() as conn:
        if conn.execute("""
            SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname NOT LIKE 'pg_%'
                AND nspname NOT IN ('information_schema','public')) OR EXISTS (
                SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace
            ) AS occupied
        """).fetchone()["occupied"]:
            raise SharedDatabaseError("restore_target_not_empty")
    try:
        with TemporaryDirectory(prefix="relay-restore-") as directory:
            raw = Path(directory) / "archive.dump"
            _trusted_archive(Path(archive), raw, env, gpg_home, signer)
            args = [_tool("pg_restore", env), "--no-owner", "--no-privileges"]
            # Check the authenticated archive before the destination is touched.
            _verify_namespace(args, raw)
            if not apply:
                return {"validated": True, "restored": False}
            child = _pg_env(url, env)
            # Produce the entire verified script before opening a write transaction. A
            # failed restore or hold rolls back the namespace, data and credentials together.
            script = Path(directory) / "restore.sql"
            with script.open("xb") as output:
                subprocess.run([*args, "--file=-", str(raw)], stdout=output, stderr=subprocess.DEVNULL,
                               timeout=900, check=True)
            subprocess.run([_tool("psql", env), "-X", "--no-password", "--single-transaction",
                            "--set=ON_ERROR_STOP=on", "--file", str(script),
                            "--file", str(Path(__file__).with_name("shared_restore_hold.sql"))],
                           env=child, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900, check=True)
    except (OSError, subprocess.SubprocessError):
        raise SharedDatabaseError("restore_failed") from None
    return {"validated": True, "restored": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser("backup", help="Sign and encrypt the historical namespace from DATABASE_URL")
    save.add_argument("--recipient", required=True)
    recover = commands.add_parser("restore", help="Verify an archive for an empty RELAY_RESTORE_DATABASE_URL")
    recover.add_argument("--apply", action="store_true", help="Restore into the explicit destination")
    for command in (save, recover):
        command.add_argument("archive", type=Path)
        command.add_argument("--signer", required=True)
        command.add_argument("--gpg-home", type=Path, required=True)
    args = parser.parse_args(argv)
    common = {"signer": args.signer, "gpg_home": args.gpg_home}
    try:
        if args.command == "backup":
            result = backup(os.environ.get("DATABASE_URL", ""), os.environ, args.archive,
                            recipient=args.recipient, **common)
        else:
            result = restore(os.environ.get("RELAY_RESTORE_DATABASE_URL", ""), os.environ, args.archive,
                             apply=args.apply, **common)
        print(json.dumps(result))
    except SharedDatabaseError as error:
        print(error.code, file=sys.stderr)
        return 1
    except ImportError:
        print("driver_unavailable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
