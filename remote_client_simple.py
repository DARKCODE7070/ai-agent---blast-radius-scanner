"""Fetch the tool list (and resource list) from REMOTE MCP servers.

Input: a JSON file with an "mcpServers" key. The user only gives transport + url;
authentication is detected automatically:

{
  "mcpServers": {
    "github": { "transport": "http", "url": "https://api.githubcopilot.com/mcp/" }
  }
}

How it works (MCP authorization spec):
  1. Probe the server with no credentials.
  2. If it answers 401, read the WWW-Authenticate header. It points to the server's
     "protected resource metadata", which names the OAuth authorization server.
  3. Run the OAuth login (browser opens once, user approves) and use the token.
  4. If it answers normally, no login is needed.
  5. If the OAuth provider has no automatic registration (GitHub), open the provider's
     "create OAuth app" page, ask the user for the client id/secret, and retry once.

Optional override per server: "auth": {"type": "none" | "oauth", ...}

Usage:  python remote_client_simple.py servers.json
Needs:  pip install langchain-mcp-adapters fastmcp
"""
import asyncio
import getpass
import json
import os
import re
import sys
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient

from schemas import MCPServersConfig

PROJECT_DIR = Path(__file__).resolve().parent

SCAN_SCOPES = ["read:user"]   # least privilege: a scanner only needs to list tools.
                              # Change this if the server hides tools for narrow scopes.
CALLBACK_PORT = 8765   # fixed, so the callback URL the user registers always matches
REGISTER_PAGES = {     # where to create an OAuth app, for providers we know
    "github.com": "https://github.com/settings/applications/new",
}

PROBE_BODY = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
               "clientInfo": {"name": "blast-radius-scanner", "version": "0.1"}},
}


async def detect_auth(url):
    """Step 1: ask the server with NO credentials and see whether it demands a login."""
    headers = {"Accept": "application/json, text/event-stream"}
    async with httpx.AsyncClient(timeout=20) as http:
        r = await http.post(url, json=PROBE_BODY, headers=headers)
        challenge = r.headers.get("www-authenticate", "")
        if r.status_code not in (401, 403) and not challenge:
            if 200 <= r.status_code < 300:
                return {"required": False}
            r.raise_for_status()
            raise RuntimeError(
                f"MCP authentication probe returned unexpected HTTP {r.status_code} from {url}"
            )

        # A server may advertise PRM in WWW-Authenticate, or only at its well-known URL.
        match = re.search(r'resource_metadata\s*=\s*"([^"]+)"', challenge, re.IGNORECASE)
        if match:
            prm_urls = [match.group(1)]
        else:
            parsed = urlparse(url)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            endpoint_path = parsed.path.rstrip("/")
            root_prm_url = f"{origin}/.well-known/oauth-protected-resource"
            prm_urls = []
            if endpoint_path:
                prm_urls.append(f"{root_prm_url}{endpoint_path}")
            prm_urls.append(root_prm_url)

        prm_url = None
        auth_servers = []
        for candidate in dict.fromkeys(prm_urls):
            prm_response = await http.get(candidate)
            if prm_response.status_code == 404:
                continue
            prm_response.raise_for_status()
            prm = prm_response.json()
            if not isinstance(prm, dict):
                raise ValueError(f"Protected resource metadata at {candidate} is not a JSON object")
            prm_url = candidate
            auth_servers = prm.get("authorization_servers", [])
            if not isinstance(auth_servers, list):
                raise ValueError(
                    f"Protected resource metadata at {candidate} has invalid authorization_servers"
                )
            break

        return {
            "required": True,
            "prm_url": prm_url,
            "auth_servers": auth_servers,
            "status": r.status_code,
        }


async def resolve_auth(server_id, cfg):
    """Step 2: if the config doesn't say how to log in, work it out ourselves."""
    auth = cfg.get("auth") or {"type": "auto"}
    if auth.get("type", "auto") != "auto":
        return cfg                                  # the user chose explicitly

    info = await detect_auth(cfg["url"])
    if not info["required"]:
        print(f"[info] {server_id}: no login required")
        return {**cfg, "auth": {"type": "none"}}

    if info["prm_url"]:
        print(f"[info] {server_id}: login required (OAuth). "
              f"Authorization server(s): {info['auth_servers'] or 'see ' + info['prm_url']}")
        return {**cfg, "auth": {"type": "oauth", "auth_servers": info["auth_servers"]}}

    # The server challenged the request but did not publish OAuth metadata.
    raise ValueError(
        f"server returned HTTP {info['status']} but no OAuth protected-resource metadata; "
        "it may require an API key or another unsupported credential"
    )


class AcceptJson(httpx.Auth):
    """Normalize OAuth token requests for providers with strict auth validation."""
    requires_response_body = True

    def __init__(self, inner):
        self.inner = inner

    @staticmethod
    def _prepare_token_request(request):
        is_token_request = request.method == "POST" and request.url.path.endswith(
            ("/token", "/access_token")
        )
        if not is_token_request:
            return request

        request.headers["Accept"] = "application/json"
        content_type = request.headers.get("Content-Type", "").split(";", 1)[0].lower()
        authorization = request.headers.get("Authorization", "")
        if (
            content_type != "application/x-www-form-urlencoded"
            or not authorization.lower().startswith("basic ")
        ):
            return request

        # MCP 1.30 also puts client_id in the form body for client_secret_basic.
        # With HTTP Basic, OAuth requires client authentication through that
        # header alone; some providers reject the duplicate client_id.
        form = parse_qsl(request.content.decode("utf-8"), keep_blank_values=True)
        form = [(key, value) for key, value in form if key != "client_id"]
        headers = dict(request.headers)
        headers.pop("content-length", None)
        headers.pop("transfer-encoding", None)
        return httpx.Request(
            request.method,
            request.url,
            headers=headers,
            content=urlencode(form),
            extensions=dict(request.extensions),
        )

    async def async_auth_flow(self, request):
        flow = self.inner.async_auth_flow(request)
        try:
            req = await flow.__anext__()
            while True:
                req = self._prepare_token_request(req)
                response = yield req
                req = await flow.asend(response)
        except StopAsyncIteration:
            return


def force_scopes(scopes):
    """The MCP library replaces our scopes with everything the server advertises
    (GitHub: repo, write:packages, gist, ...). Override that so we ask for less."""
    wanted = " ".join(scopes) if isinstance(scopes, list) else scopes
    try:
        from mcp.client.auth import oauth2
        oauth2.get_client_metadata_scopes = lambda *args, **kwargs: wanted
    except Exception:
        print("[warn] could not limit OAuth scopes; the server's full scope list will be requested")


def make_connection(cfg):
    """Step 3: copy the server's settings and add authentication if requested."""
    conn = dict(cfg)
    conn.setdefault("transport", "http")
    if "url" not in conn or conn["transport"] not in ("http", "streamable_http", "sse"):
        raise ValueError("only remote servers are supported: need a 'url' and an http transport")
    auth = conn.pop("auth", None) or {}      # our own key; remove it before the library sees it
    kind = auth.get("type", "none")

    if kind == "oauth":                    # discovery + browser login, handled by FastMCP
        from fastmcp.client.auth import OAuth
        options = {
            "mcp_url": cfg["url"],
            "scopes": auth.get("scopes"),
            "client_id": auth.get("client_id"),
            "client_secret": auth.get("client_secret"),
            "callback_port": CALLBACK_PORT,
        }
        if auth.get("client_secret_env"):
            options["client_secret"] = os.environ[auth["client_secret_env"]]
        if auth.get("scopes"):
            force_scopes(auth["scopes"])
        conn["auth"] = AcceptJson(OAuth(**{k: v for k, v in options.items() if v}))

    elif kind != "none":
        raise ValueError(f"unknown auth type: {kind}")
    return conn


def input_schema_from_tool(tool) -> dict[str, Any] | None:
    """Read either MCP SDK spelling without treating an empty schema as missing."""
    input_schema = getattr(tool, "inputSchema", None)
    if input_schema is None:
        input_schema = getattr(tool, "input_schema", None)
    return input_schema


async def fetch(server_id, cfg):
    """Step 4: connect, ask for tools and resources, return them as plain dicts."""
    client = MultiServerMCPClient({server_id: make_connection(cfg)})
    async with client.session(server_id) as session:
        tools = (await session.list_tools()).tools
        try:
            resources = (await session.list_resources()).resources
        except Exception:                    # many servers have no resources
            resources = []

    return {
        "tools": [{
            "name": t.name,
            "description": t.description,
            # mcp 1.x says inputSchema, mcp 2.x says input_schema
            "inputSchema": input_schema_from_tool(t),
            "annotations": (
                t.annotations.model_dump(by_alias=True, exclude_none=True)
                if t.annotations else None
            ),
            "type_hints": type_hints_from_annotations(t.annotations),
        } for t in tools],
        "resources": [{"uri": str(r.uri), "name": r.name, "description": r.description}
                      for r in resources],
    }


def type_hints_from_annotations(annotations: Any) -> dict[str, bool] | None:
    """Keep MCP's four standard hints in the spelling expected by the analyzer."""
    if annotations is None:
        return None

    values = annotations.model_dump(by_alias=True, exclude_none=True)
    hint_names = (
        "readOnlyHint",
        "destructiveHint",
        "idempotentHint",
        "openWorldHint",
    )
    hints = {name: values[name] for name in hint_names if name in values}
    return hints or None


def real_error(e):
    """MCP wraps errors in groups; return the inner one."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def ask_for_client(auth_servers):
    """The OAuth provider can't register us automatically. Guide the user, once."""
    if not sys.stdin.isatty():                 # nobody to ask (e.g. running in CI)
        return None
    host = urlparse(auth_servers[0]).netloc if auth_servers else ""
    page = REGISTER_PAGES.get(host)
    print(f"\n  {host or 'This provider'} does not allow automatic registration.")
    print("  Create an OAuth app there, with this callback URL:")
    print(f"      http://localhost:{CALLBACK_PORT}/callback")
    if page:
        print(f"  Opening {page} in your browser...")
        webbrowser.open(page)
    client_id = input("  Client ID (blank to skip this server): ").strip()
    if not client_id:
        return None
    secret = getpass.getpass("  Client secret (hidden; blank if none): ").strip()
    return client_id, secret


async def scan(server_id, cfg):
    """Resolve auth and fetch. If registration fails, ask the user once and retry."""
    cfg = await resolve_auth(server_id, cfg)
    for attempt in (1, 2):
        is_oauth = (cfg.get("auth") or {}).get("type") == "oauth"
        timeout = 300 if is_oauth else 60      # OAuth needs time for a human to log in
        try:
            return await asyncio.wait_for(fetch(server_id, cfg), timeout=timeout)
        except Exception as e:
            err = real_error(e)
            if "incorrect_client_credentials" in str(err):
                raise ValueError("the provider rejected the client ID/secret "
                                 "(the client secret is probably wrong or missing)")
            if attempt == 2 or type(err).__name__ != "OAuthRegistrationError":
                raise err
            creds = ask_for_client((cfg.get("auth") or {}).get("auth_servers", []))
            if not creds:
                raise err
            cfg = {**cfg, "auth": {"type": "oauth", "client_id": creds[0],
                                   "client_secret": creds[1] or None,
                                   "scopes": SCAN_SCOPES}}


async def scan_servers(
    path: str | Path,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Scan every configured server and save both per-server and combined catalogs."""
    config_path = Path(path).expanduser()
    config = MCPServersConfig.model_validate_json(config_path.read_text(encoding="utf-8"))
    destination = Path(output_dir) if output_dir else PROJECT_DIR
    destination.mkdir(parents=True, exist_ok=True)

    catalog: dict[str, Any] = {}
    for server_id, server_config in config.mcp_servers.items():
        cfg = server_config.model_dump(mode="json", exclude_none=True)
        try:
            data = await scan(server_id, cfg)
        except Exception as error:
            err = real_error(error)
            raise RuntimeError(
                f"Failed to scan {server_id}: {type(err).__name__}: {err}"
            ) from err

        per_server_path = destination / f"{server_id}_tools.json"
        per_server_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        catalog[server_id] = data
        print(f"[ok]   {server_id}: {len(data['tools'])} tools, "
              f"{len(data['resources'])} resources -> {per_server_path.name}")

    catalog_path = destination / "tool_catalog.json"
    catalog_path.write_text(
        json.dumps({"mcpServers": catalog}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"[ok]   combined catalog -> {catalog_path.name}")
    return {"mcpServers": catalog}


async def main(path: str | Path) -> None:
    """CLI entry point for scanning a validated servers.json file."""
    await scan_servers(path)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python remote_client_simple.py <servers.json>")
    asyncio.run(main(sys.argv[1]))
