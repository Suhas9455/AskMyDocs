"""Generate the admin password hash and token secret for .env:   python -m app.make_admin_hash"""
import getpass
import hashlib
import os
import secrets

if __name__ == "__main__":
    pw = getpass.getpass("Choose admin password: ")
    if len(pw) < 10 or pw != getpass.getpass("Repeat: "):
        raise SystemExit("Passwords differ or are shorter than 10 characters.")
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    print("\nAdd these to .env:\n")
    print("ADMIN_USERNAME=admin")
    print(f"ADMIN_PASSWORD_HASH=scrypt:{salt.hex()}:{h.hex()}")
    print(f"ADMIN_SECRET={secrets.token_urlsafe(48)}")
