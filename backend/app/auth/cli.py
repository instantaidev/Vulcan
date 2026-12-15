"""Administration from the command line:  python -m app.auth.cli <command>   (run from backend/)

  create-user --email E --name N --persona P [--scope plants=1710,1010] [--admin]   (no password: first login uses
                                                                                     Forgot Password)
  seed-demo                 one user per persona plus one admin; idempotent
  list-users
  disable-user EMAIL | enable-user EMAIL
  clear-lockout EMAIL
  export-personas [FILE]    YAML to FILE or the screen
  import-personas FILE      validated, all or nothing
  issue-initial-passwords [--out PATH] [--force]
                            give each enabled department-directory user without a password a random one and write
                            them to credential.md (local only, mode 0600, never printed). --force overwrites the file
                            and re-issues passwords that this command issued earlier; self-chosen ones are never touched.
  expire-initial-passwords [--out PATH]
                            handoff: clear every password this command issued, end those sessions, delete the file

Passwords are never written to disk. seed-demo prints generated passwords once.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import stat
import sys
from pathlib import Path

from .. import persona_config
from .container import Container, current_container
from .models import User
from .services.common import new_id, normalise_email

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ADMIN_EMAIL = "admin@example.com"


# SEC-001 (9 Dec 2026): outside the project, so a copy of the folder never carries initial passwords
CREDENTIAL_FILE = Path(os.getenv("VULCAN_SECRETS_DIR") or Path.home() / ".config" / "vulcan-sap-dashboard") / "credential.md"
INITIAL = "initial"  # users.password_issued_by while the password is one issued for the credential file


class CliError(Exception):
    pass


def parse_scope(text: str | None) -> dict | None:
    """'plants=1710,1010' -> {'plants': ['1710', '1010']}"""
    if not text:
        return None
    scope: dict = {}
    for part in text.split(";"):
        key, _, values = part.partition("=")
        scope[key.strip()] = [v.strip() for v in values.split(",") if v.strip()]
    errors = persona_config.validate_scope(scope)
    if errors:
        raise CliError("; ".join(errors))
    return scope


def create_user(c: Container, email: str, name: str, persona: str, scope: dict | None = None, admin: bool = False,
                password: str | None = None) -> User:
    email = normalise_email(email)
    if not EMAIL_RE.match(email):
        raise CliError(f"'{email}' is not a valid email address.")
    if c.store.users.get_by_email(email):
        raise CliError(f"A user with {email} already exists.")
    if c.personas.get(persona) is None:
        raise CliError(f"Unknown or invalid persona '{persona}'. Valid: {', '.join(c.personas.all())}.")
    if not name.strip():
        raise CliError("A display name is required.")
    password_hash = None
    if password is not None:
        violation = c.policy.check(password, email)
        if violation:
            raise CliError(f"Password rejected: {violation.message}")
        password_hash = c.hasher.hash(password)
    user = User(id=new_id(), email=email, display_name=name.strip(), persona_id=persona, password_hash=password_hash,
                scope=scope, is_admin=admin, created_at=c.clock.now())
    c.store.users.add(user)
    if password_hash:
        c.store.users.add_password_history(user.id, password_hash, c.clock.now())
    c.auditor.record("user_created", user_id=user.id, admin=admin, has_password=bool(password_hash), via="cli")
    return user


def seed_demo(c: Container, out=print) -> list[tuple[str, str]]:
    """Create any missing demo users. Returns (email, password) for the ones created now."""
    shared = os.getenv("DEMO_USER_PASSWORD") or None
    created = []
    plan = [(f"{p.demo_name or p.role}".lower().replace(" ", ".") + "@example.com", p.demo_name or p.role, p.id, False)
            for p in (persona_config.parse(r) for r in c.personas.raw()) if not p.requires_user_scope]
    plan.append((ADMIN_EMAIL, "Demo Admin", "department-admin", True))
    for email, name, persona, admin in plan:
        if c.store.users.get_by_email(email):
            out(f"exists   {email}")
            continue
        password = shared or "-".join(secrets.token_hex(2) for _ in range(5))
        create_user(c, email, name, persona, admin=admin, password=password)
        created.append((email, password))
        out(f"created  {email:<32} persona={persona}{'  (admin)' if admin else ''}")
    if created:
        out("")
        out("Passwords (shown once, not saved anywhere):" if not shared else "All created users have the password from DEMO_USER_PASSWORD.")
        if not shared:
            for email, password in created:
                out(f"  {email:<32} {password}")
    return created


def _initial_password(c: Container, email: str) -> str:
    for _ in range(20):
        password = "-".join(secrets.token_hex(2) for _ in range(5))
        if c.policy.check(password, email) is None:
            return password
    raise CliError("Could not generate a password that passes the password policy.")


def _credential_text(rows: list[tuple[User, str]], unchanged: list[User], login_url: str) -> str:
    def cell(text: str) -> str:
        return text.replace("|", "/")
    lines = ["# Initial passwords (LOCAL ONLY)", "",
             "**Local only. Do not commit, email or share this file.** It is git-ignored. Each person replaces their "
             "password with Forgot password at handoff (`python -m app.auth.cli expire-initial-passwords` clears these).",
             "", f"Login: {login_url}", "", "| Name | Email | Departments | Initial password |", "|---|---|---|---|"]
    for u, password in rows:
        lines.append(f"| {cell(u.display_name)} | {u.email} | {cell(' + '.join(u.directory_departments or []))} | `{password}` |")
    if unchanged:
        lines += ["", "Unchanged (already have a password of their own, not shown):", ""]
        lines += [f"- {u.display_name} ({u.email})" for u in unchanged]
    return "\n".join(lines) + "\n"


def issue_initial_passwords(c: Container, path: Path = CREDENTIAL_FILE, force: bool = False) -> tuple[int, int]:
    """Set a random password for each enabled directory user without one. Returns (issued, unchanged).
    Passwords go only to the 0600 file, never to stdout or logs. Nothing changes if the file cannot be written."""
    from .. import config
    path = Path(path)
    if path.exists() and not force:
        raise CliError(f"{path} already exists. Nothing was changed. Use --force to overwrite it "
                       "(this also issues new passwords to people who still have their initial one).")
    users = [u for u in c.store.users.list() if u.source == "directory" and not u.disabled]
    todo = [u for u in users if not u.password_hash or (force and u.password_issued_by == INITIAL)]
    unchanged = [u for u in users if u not in todo]
    issued = [(u, _initial_password(c, u.email)) for u in todo]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        os.fchmod(fh.fileno(), stat.S_IRUSR | stat.S_IWUSR)
        fh.write(_credential_text(issued, unchanged, f"{config.FRONTEND_ORIGIN.rstrip('/')}/login"))
    for u, password in issued:
        u.password_hash, u.password_issued_by = c.hasher.hash(password), INITIAL
        c.store.users.update(u)
        c.store.users.add_password_history(u.id, u.password_hash, c.clock.now())
        c.sessions.revoke_all_for_user(u.id)
        c.auditor.record("initial_password_issued", user_id=u.id, via="cli")
    return len(issued), len(unchanged)


def expire_initial_passwords(c: Container, path: Path = CREDENTIAL_FILE) -> tuple[int, bool]:
    """Handoff. Clears only passwords issued by `issue_initial_passwords`; returns (cleared, file deleted)."""
    cleared = 0
    for u in c.store.users.list():
        if u.source == "directory" and u.password_issued_by == INITIAL:
            u.password_hash, u.password_issued_by = None, None
            c.store.users.update(u)
            c.sessions.revoke_all_for_user(u.id)
            c.auditor.record("initial_password_expired", user_id=u.id, via="cli")
            cleared += 1
    path = Path(path)
    deleted = path.exists()
    if deleted:
        path.unlink()
    return cleared, deleted


def run(argv: list[str], container: Container | None = None, out=print) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.auth.cli", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create-user")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--persona", required=True)
    p.add_argument("--scope", help="for example plants=1710,1010")
    p.add_argument("--admin", action="store_true")
    sub.add_parser("seed-demo")
    sub.add_parser("list-users")
    for name in ("disable-user", "enable-user", "clear-lockout"):
        sub.add_parser(name).add_argument("email")
    sub.add_parser("export-personas").add_argument("file", nargs="?")
    sub.add_parser("import-personas").add_argument("file")
    p = sub.add_parser("issue-initial-passwords")
    p.add_argument("--out", default=str(CREDENTIAL_FILE))
    p.add_argument("--force", action="store_true")
    sub.add_parser("expire-initial-passwords").add_argument("--out", default=str(CREDENTIAL_FILE))
    args = parser.parse_args(argv)

    try:
        c = container or current_container()
        if args.cmd == "create-user":
            user = create_user(c, args.email, args.name, args.persona, parse_scope(args.scope), args.admin)
            out(f"Created {user.email} (persona {user.persona_id}) with no password.")
            out("They set one with Forgot Password on the login page: the code arrives through the configured channel.")
        elif args.cmd == "seed-demo":
            seed_demo(c, out)
        elif args.cmd == "list-users":
            for u in c.store.users.list():
                flags = ", ".join(f for f, on in (("admin", u.is_admin), ("disabled", u.disabled),
                                                  ("no password yet", not u.password_hash)) if on)
                scope = f" scope={u.scope}" if u.scope else ""
                out(f"{u.email:<34} {u.display_name:<20} {u.persona_id:<20}{scope}{'  [' + flags + ']' if flags else ''}")
            if not c.store.users.list():
                out("No users yet. Run:  python -m app.auth.cli seed-demo")
        elif args.cmd in ("disable-user", "enable-user"):
            user = c.store.users.get_by_email(normalise_email(args.email))
            if not user:
                raise CliError(f"No user {args.email}.")
            user.disabled = args.cmd == "disable-user"
            c.store.users.update(user)
            if user.disabled:
                c.sessions.revoke_all_for_user(user.id)
            c.auditor.record("user_disabled" if user.disabled else "user_enabled", user_id=user.id, via="cli")
            out(f"{user.email} is now {'disabled' if user.disabled else 'enabled'}.")
        elif args.cmd == "clear-lockout":
            c.login.clear_lockout(args.email)
            c.auditor.record("lockout_cleared", identifier=normalise_email(args.email), via="cli")
            out(f"Cleared the lockout for {normalise_email(args.email)}. A running server picks it up on the next attempt.")
        elif args.cmd == "export-personas":
            text = persona_config.dump_yaml(c.personas.raw())
            if args.file:
                with open(args.file, "w", encoding="utf-8") as fh:
                    fh.write(text)
                out(f"Wrote {args.file}")
            else:
                out(text)
        elif args.cmd == "issue-initial-passwords":
            issued, unchanged = issue_initial_passwords(c, Path(args.out), args.force)
            out(f"Wrote {args.out} (mode 0600): {issued} initial passwords issued, {unchanged} unchanged. "
                "Passwords are not shown here.")
        elif args.cmd == "expire-initial-passwords":
            cleared, deleted = expire_initial_passwords(c, Path(args.out))
            out(f"Cleared {cleared} initial passwords{' and deleted ' + args.out if deleted else ''}. "
                "Those people set their own with Forgot password.")
        elif args.cmd == "import-personas":
            items = persona_config.load_yaml(args.file)
            c.personas.import_items(items)
            out(f"Imported {len(items)} personas.")
        return 0
    except (CliError, persona_config.PersonaConfigError) as exc:
        lines = exc.errors if isinstance(exc, persona_config.PersonaConfigError) else [str(exc)]
        for line in lines:
            print(f"error: {line}", file=sys.stderr)
        return 2


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
