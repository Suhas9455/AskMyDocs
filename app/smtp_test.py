"""Test the SMTP settings in .env and show exactly which step fails.

    python -m app.smtp_test            # normal
    python -m app.smtp_test --debug    # also prints the raw SMTP conversation
"""
import platform
import smtplib
import ssl
import sys

from . import config
from .mailer import smtp_login


DEBUG = "--debug" in sys.argv

# --debug prints the raw SMTP conversation; hide anything that contains the password (base64 is not encryption)
_orig_print = smtplib.SMTP._print_debug
_hide_next = [False]


def _safe_print(self, *args):
    if len(args) > 1 and args[0] == "send:":
        body = str(args[1])
        if "AUTH PLAIN" in body:
            args = ("send:", "'AUTH PLAIN <hidden>'")
        elif "AUTH LOGIN" in body:
            _hide_next[0] = True
        elif _hide_next[0]:
            args, _hide_next[0] = ("send:", "'<hidden>'"), False
    _orig_print(self, *args)


smtplib.SMTP._print_debug = _safe_print


def show_cert(sock) -> None:
    """Who is really answering? Google's own certificate, or an antivirus/proxy re-signing the traffic?"""
    try:
        issuer = dict(x[0] for x in sock.getpeercert()["issuer"])
        print("   certificate issued by:", issuer.get("organizationName"), "/", issuer.get("commonName"))
    except Exception as e:
        print("   (could not read certificate:", e, ")")


def attempt(label: str, port: int, implicit_tls: bool) -> bool:
    print(f"\n--- {label}: {config.SMTP_HOST}:{port} ---")
    ctx = ssl.create_default_context()
    try:
        if implicit_tls:
            server = smtplib.SMTP_SSL(config.SMTP_HOST, port, timeout=20, context=ctx)
        else:
            server = smtplib.SMTP(config.SMTP_HOST, port, timeout=20)
        with server:
            if DEBUG:
                server.set_debuglevel(1)
            if implicit_tls:
                show_cert(server.sock)
            print("1. connected:", server.ehlo()[0], "(250 = OK)")
            if not implicit_tls:
                server.starttls(context=ctx)
                server.ehlo()
                print("2. STARTTLS ok")
                show_cert(server.sock)
            smtp_login(server)
            print("3. LOGIN OK  -> these settings work")
            return True
    except smtplib.SMTPAuthenticationError as e:
        print(f"LOGIN REJECTED ({e.smtp_code}): Gmail did not accept this username + app password.")
        print("   -> create a NEW app password for exactly this account and put it in SMTP_PASSWORD")
    except smtplib.SMTPServerDisconnected as e:
        print("CONNECTION CUT during the exchange:", e)
        print("   -> usually antivirus 'email shield' / firewall / network blocking this port")
    except Exception as e:
        print("FAILED:", type(e).__name__, e)
    return False


if __name__ == "__main__":
    if not config.SMTP_HOST:
        raise SystemExit("SMTP_HOST is empty in .env (dev mode: links are printed in the API console).")
    pw = config.SMTP_PASSWORD
    print(f"python {platform.python_version()}  {ssl.OPENSSL_VERSION}")
    print(f"user={config.SMTP_USER!r}  password length={len(pw)}  contains spaces={' ' in pw}  "
          f"has quotes={'\"' in pw or chr(39) in pw}")
    print("(a Google app password is exactly 16 letters, no spaces)")
    ok = attempt("STARTTLS", 587, False)
    ok = attempt("SSL", 465, True) or ok
    print("\nResult:", "at least one method works" if ok else "both methods failed")
    if ok:
        print("Use SMTP_PORT=587 + SMTP_SSL=false, or SMTP_PORT=465 + SMTP_SSL=true, whichever printed LOGIN OK.")