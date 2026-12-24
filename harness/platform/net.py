"""Calls to URLs somebody typed in. A webhook URL must be https on a public address: private, loopback, link-local
and metadata ranges are refused, for every address the name resolves to. The connection then goes to the address
that was checked, so a name that changes its answer in between (DNS rebinding) gains nothing. Redirects are not followed."""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit

MAX_URL = 500


class Refused(ValueError):
    """The URL points somewhere the service must not call."""


def check_url(url):
    """The parts of an acceptable URL, or Refused. No network access."""
    if not isinstance(url, str) or len(url) > MAX_URL or any(ord(c) <= 32 or ord(c) > 126 for c in url):
        raise Refused("that is not a URL")
    try:
        u = urlsplit(url)
        port = u.port or 443
    except ValueError:
        raise Refused("that is not a URL")
    if u.scheme != "https":
        raise Refused("webhook URLs must use https")
    if not u.hostname or u.username is not None or u.password is not None:
        raise Refused("a webhook URL is https://host/path, without a user name")
    if port not in (443, 8443):
        raise Refused("webhook URLs use port 443 or 8443")
    host = u.hostname.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.replace(".", "").isdigit() or host.endswith((".local", ".internal", ".localhost", ".lan", ".home.arpa")):
            raise Refused("webhook URLs need a public host name")
    else:
        public(ip)
    return host, port, (u.path or "/") + (f"?{u.query}" if u.query else "")


def public(ip):
    mapped = getattr(ip, "ipv4_mapped", None)
    ip = mapped or ip
    if not ip.is_global or ip.is_multicast:
        raise Refused(f"{ip} is not a public address")
    return ip


def resolve(host, port, getaddrinfo=socket.getaddrinfo):
    """Every address of the host, all of them public."""
    found = []
    for *_, addr in getaddrinfo(host, port, type=socket.SOCK_STREAM):
        found.append(str(public(ipaddress.ip_address(addr[0].split("%")[0]))))
    if not found:
        raise Refused(f"{host} has no address")
    return found


class _Pinned(http.client.HTTPSConnection):
    """Connects to one checked address, and still verifies the certificate for the host name."""

    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        sock = socket.create_connection((self.address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def post(url, body: bytes, headers, timeout=10, getaddrinfo=socket.getaddrinfo, connection=_Pinned):
    """One POST. 2xx is success; anything else, a redirect included, raises ConnectionError and is retried later."""
    host, port, path = check_url(url)
    try:
        address = resolve(host, port, getaddrinfo)[0]
    except socket.gaierror as e:
        raise ConnectionError(f"{host}: {e.strerror or 'name not found'}")
    c = connection(host, port, address, timeout)
    try:
        c.request("POST", path, body=body, headers=dict(headers, **{"Content-Type": "application/json", "User-Agent": "mailroom-webhooks"}))
        status = c.getresponse().status
    except (OSError, http.client.HTTPException) as e:
        raise ConnectionError(f"{host}: {type(e).__name__}")
    finally:
        c.close()
    if not 200 <= status < 300:
        raise ConnectionError(f"{host} answered {status}")
    return {"status": status}
