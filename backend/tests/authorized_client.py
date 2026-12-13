"""Business-flow tests use the same per-instance session header as the desktop client."""
from fastapi.testclient import TestClient


class AuthorizedClient(TestClient):
    def __init__(self, app, *args, **kwargs):
        super().__init__(app, *args, **kwargs)
        self.headers["X-ProofVault-Session"] = app.state.write_token
