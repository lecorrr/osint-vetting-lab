"""Use cases: each takes a session and the acting user, checks access, does the work in one
transaction and writes the audit log. The API and the CLI are thin layers over these."""
