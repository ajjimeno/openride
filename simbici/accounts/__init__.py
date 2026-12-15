"""Online accounts: the hosted service riders sign up to (``openride accounts``).

It runs on a server, next to the relay, and is not needed to ride. Install it with
``pip install "openride[server]"``.

- ``db``: the SQLite database and its migrations.
- ``passwords``: the password rules and Argon2id hashing.
- ``mail``: sending email (SMTP).
- ``pages``: the HTML.
- ``app``: the web application and its settings.
"""
