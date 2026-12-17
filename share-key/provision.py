"""Create a random owner password and the D1 statement to install its salted verifier."""
import base64
import hashlib
import re
import secrets
import sys

def encode(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

def provision(name):
    if not re.fullmatch("[a-z][a-z0-9_-]{2,31}", name):
        raise ValueError("Invalid owner name")
    password = secrets.token_urlsafe(16)
    salt = secrets.token_bytes(16)
    tag = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100000)
    version = secrets.token_urlsafe(16)
    sql = ("INSERT OR REPLACE INTO workspace_owner "
           "(id,username,password_salt,password_tag,session_version,enabled) "
           f"VALUES(1,'{name}','{encode(salt)}','{encode(tag)}','{version}',1);")
    return password, sql

if __name__ == "__main__":
    if not sys.stdout.isatty() or len(sys.argv) != 2:
        raise SystemExit("Run in a private terminal with one owner name.")
    password, sql = provision(sys.argv[1])
    print("Save your password privately", password)
    print("Apply only the following statement in your D1 console")
    print(sql)
