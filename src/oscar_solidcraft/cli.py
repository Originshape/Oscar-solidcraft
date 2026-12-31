"""The ``oscar-solidcraft`` command.

* No arguments: the ACP agent on stdin/stdout (what SolidCraft runs).
* ``--version``: prints ``oscar-solidcraft <version>`` at once. SolidCraft gives a built-in agent's ``--version``
  3 s with no network, so this path imports nothing but the version.
* ``login [--device] [--api-url URL]``, ``logout``, ``status``, ``share [on|off]``: for a person at a terminal
  (SolidCraft's "sign in with a code" method tells the user to run ``login --device``). Signing in to a server that is
  not OriginShape's own prints a warning first (``server_warning``): whoever runs it receives the messages, pictures
  and tool results.
"""

from __future__ import annotations

import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if args in (["--version"], ["-V"]):
        print(f"oscar-solidcraft {__version__}")
        return 0
    if not args:
        from .acp import run_agent

        return run_agent()
    return _commands(args)


def _commands(args: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="oscar-solidcraft",
        description="Oscar for SolidCraft. Without a command it runs as an Agent Client Protocol agent on "
                    "stdin/stdout (add it in SolidCraft: Preferences > AI > Add agent > Custom command).")
    parser.add_argument("--version", "-V", action="version", version=f"oscar-solidcraft {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")
    login = commands.add_parser("login", help="sign in to OriginShape")
    login.add_argument("--device", action="store_true", help="sign in with a code (for a computer without a browser)")
    login.add_argument("--api-url", metavar="URL", help="use this OriginShape server from now on (saved)")
    commands.add_parser("logout", help="sign out of OriginShape")
    commands.add_parser("status", help="show who is signed in, credits and where the sign-in is kept")
    share = commands.add_parser("share", help="share a copy of your chats with OriginShape, or stop")
    share.add_argument("choice", nargs="?", choices=("on", "off"), help="without one: show the current choice")
    options = parser.parse_args(args)
    from . import status

    status.install_hooks()
    try:
        if options.command == "login":
            return _login(options.device, options.api_url)
        if options.command == "logout":
            return _logout()
        if options.command == "status":
            return _status()
        if options.command == "share":
            return _share(options.choice or "")
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    parser.print_help()
    return 2


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def server_warning(server: str) -> str:
    """The warning for signing in to ``server``, or ``""`` for OriginShape's own."""
    from .auth import config
    from .auth.transport import host_of

    if server == config.DEFAULT_API_URL:
        return ""
    return (f"Warning: you are signing in to {host_of(server)}, not OriginShape ({config.DEFAULT_API_URL}). Oscar "
            "will send your messages, attached files, pictures of your design and SolidCraft's tool results there, "
            "and that server decides what the model does. Only continue if you trust it. To go back to OriginShape: "
            f"oscar-solidcraft login --api-url {config.DEFAULT_API_URL}")


def _login(device: bool, api_url: str | None) -> int:
    import threading

    from .auth import config, keystore
    from .auth.device import DeviceSignIn
    from .auth.loopback import LoopbackSignIn
    from .auth.session import get_session
    from .auth.transport import AuthError
    from .status import format_credits

    try:
        if api_url is not None:
            config.save_server(api_url)
        server = config.api_url()
    except AuthError as e:
        return _fail(str(e))
    except OSError as e:
        return _fail(f"Could not save the server address ({type(e).__name__}).")
    warning = server_warning(server)
    if warning:
        print(warning + "\n", file=sys.stderr, flush=True)
    cancelled = threading.Event()
    try:
        if device:
            flow = DeviceSignIn(server)
            code = flow.start()
            print(f"To sign in to OriginShape, open:\n\n    {code.verification_uri}\n\nand enter the code:\n\n"
                  f"    {code.user_code}\n")
            if code.verification_uri_complete:
                print(f"(Or open {code.verification_uri_complete}, which has the code in it.)\n")
            print("Waiting for you to approve it... (Ctrl-C to stop)", flush=True)
            tokens = flow.poll(cancelled)
        else:
            with LoopbackSignIn(server) as flow:
                url = flow.prepare()
                opened = flow.open()
                print("Opening your browser to sign in to OriginShape..." if opened
                      else "Open this link in your browser to sign in to OriginShape:")
                print(f"\n    {url}\n" if not opened else f"If it didn't open, go to:\n\n    {url}\n", flush=True)
                tokens = flow.wait(cancelled)
        auth = get_session(server)
        auth.complete_sign_in(tokens)
    except KeyboardInterrupt:
        cancelled.set()
        raise
    except AuthError as e:
        return _fail(f"Signing in didn't work: {e}")
    try:
        snapshot = auth.account(force=True)
        print(f"Signed in as {snapshot.email or 'your OriginShape account'} "
              f"({format_credits(snapshot.credits_balance)}).")
    except AuthError:
        print("Signed in to OriginShape.")
    if auth.last_store_error:
        print(f"Note: the sign-in could not be saved ({auth.last_store_error}); it lasts until this command ends.")
    if keystore.file_notice_pending():
        print(keystore.file_notice_text())
        keystore.acknowledge_file_notice()
    print("You can use Oscar in SolidCraft now (press Connect again in the Assistant panel if it is waiting).")
    return 0


def _logout() -> int:
    from .auth.session import get_session
    from .auth.transport import AuthError

    try:
        auth = get_session()
        was_signed_in = auth.has_session()
        auth.sign_out()
    except AuthError as e:
        return _fail(str(e))
    print("Signed out of OriginShape." if was_signed_in else "You were not signed in.")
    return 0


def _share(wanted: str) -> int:
    from . import sharing
    from .auth.session import get_session
    from .auth.transport import AuthError

    try:
        auth = get_session()
        email = auth.email if auth.has_session() else ""
    except AuthError as e:
        return _fail(str(e))
    if not email:
        return _fail("Sign in to OriginShape first: oscar-solidcraft login")
    if wanted == "on":
        print(sharing.NOTICE.replace("**", "").replace("`", ""))
    snapshot = None
    if wanted != "off":
        try:
            snapshot = auth.account()
        except AuthError:   # offline: the choice is kept all the same
            pass
    print(sharing.run_command(wanted, auth.api_url, email,
                              needs_terms=snapshot is not None and snapshot.needs_terms,
                              app_url=snapshot.link_app if snapshot is not None else "").replace("`", ""))
    return 0 if not wanted or sharing.shares(auth.api_url, email) == (wanted == "on") else 1


def _status() -> int:
    import os

    from . import identity, logs, sharing
    from .auth import account, config, keystore
    from .auth.session import get_session
    from .auth.transport import AuthError, SignedOut
    from .status import format_credits

    rows: list[tuple[str, str]] = [("Version", f"oscar-solidcraft {__version__}")]
    source = ("OSCAR_API_URL" if (os.environ.get(config.ENV_API_URL) or "").strip()
              else "saved with login --api-url" if config.saved_server() else "default")
    try:
        server = config.api_url()
    except AuthError as e:
        return _fail(str(e))
    rows.append(("Server", f"{server} ({source})"))
    store = keystore.backend_name()
    where = {"keychain": f'macOS keychain, item "{keystore.SERVICE}"',
             "credman": f'Windows Credential Manager, "{keystore.SERVICE}"',
             "secret-service": f'Secret Service (keyring), "{keystore.SERVICE}"',
             "file": f"file {keystore.credential_file_path()}",
             "memory": "memory (this process only; OSCAR_CREDENTIAL_STORE=memory)"}.get(store, store)
    rows.append(("Credentials", where))
    signed_in = False
    auth = get_session(server)
    if not auth.has_session():
        rows.append(("Signed in", "no (run: oscar-solidcraft login)"))
    else:
        try:
            snapshot = auth.account(force=True)
            signed_in = True
            rows.append(("Signed in as", snapshot.email or "(no email)"))
            if snapshot.waitlisted:
                rows.append(("Account", "waiting for approval"))
            elif snapshot.suspended:
                rows.append(("Account", "suspended"))
            else:
                rows.append(("Credits", format_credits(snapshot.credits_balance)))
            rows.append(("Your chats", {True: "shared with OriginShape (stop: oscar-solidcraft share off)",
                                        False: "not shared", None: "not shared (Oscar asks in the chat)"}
                         [sharing.choice(server, snapshot.email)]))
            update = account.client_update(snapshot)
            if update:
                rows.append(("Update", f"{snapshot.client_latest_version or 'a newer version'} "
                                       f"{'is required' if update == 'required' else 'is available'}: "
                                       f"{identity.UPDATE_COMMAND}"))
        except SignedOut:
            rows.append(("Signed in", "no: the sign-in has ended (run: oscar-solidcraft login)"))
        except AuthError as e:
            signed_in = True
            rows.append(("Signed in as", f"{auth.email or '(unknown)'} (could not check: {e})"))
    rows.append(("Logs", logs.log_dir()))
    width = max(len(name) for name, _ in rows)
    for name, value in rows:
        print(f"{name + ':':<{width + 1}} {value}")
    return 0 if signed_in else 1
