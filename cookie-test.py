#!/usr/bin/env python3
import requests
from urllib.parse import urljoin

BASE_URL = "https://earnwavesolution.com"

http_session = requests.Session()
findings = []


def set_cookie_headers(response):
    """Return every Set-Cookie header without incorrectly joining them."""
    raw_headers = getattr(response.raw, "headers", None)
    if raw_headers and hasattr(raw_headers, "getlist"):
        return raw_headers.getlist("Set-Cookie")
    header = response.headers.get("Set-Cookie")
    return [header] if header else []


def audit_set_cookie(header, response_url):
    """Report security attributes without displaying the cookie value."""
    parts = [part.strip() for part in header.split(";")]
    cookie_pair = parts[0]
    cookie_name = cookie_pair.split("=", 1)[0].strip() or "<unnamed>"
    attributes = {part.split("=", 1)[0].strip().lower() for part in parts[1:]}
    same_site = next(
        (
            part.split("=", 1)[1].strip()
            for part in parts[1:]
            if part.lower().startswith("samesite=")
        ),
        None,
    )

    print(f"  Cookie     : {cookie_pair}")
    print(f"  Secure     : {'secure' in attributes}")
    print(f"  HttpOnly   : {'httponly' in attributes}")
    print(f"  SameSite   : {same_site or 'MISSING'}")

    cookie_findings = []
    if response_url.lower().startswith("https://") and "secure" not in attributes:
        cookie_findings.append("missing Secure on an HTTPS response")
    if "httponly" not in attributes:
        cookie_findings.append("missing HttpOnly; client-side scripts can read it")
    if same_site is None:
        cookie_findings.append("missing explicit SameSite policy")
    elif same_site.lower() not in {"strict", "lax", "none"}:
        cookie_findings.append(f"has unrecognized SameSite value {same_site!r}")
    elif same_site.lower() == "none" and "secure" not in attributes:
        cookie_findings.append("uses SameSite=None without Secure")

    for finding in cookie_findings:
        message = f"{cookie_name}: {finding} ({response_url})"
        findings.append(message)
        print(f"  [!] {finding}")

    if not cookie_findings:
        print("  [OK] Recommended cookie attributes are present.")


def audit_response(response):
    headers = set_cookie_headers(response)
    if not headers:
        print("  No Set-Cookie header.")
        return

    for header in headers:
        audit_set_cookie(header, response.url)


def print_cookies():
    """Print cookies currently stored by this HTTP session."""

    print("\n" + "=" * 65)
    print("COOKIES STORED IN SESSION")
    print("=" * 65)

    if not http_session.cookies:
        print("No cookies received.")
        return

    for cookie in http_session.cookies:
        print(f"\nName       : {cookie.name}")
        print(f"Value      : {cookie.value}")
        print(f"Domain     : {cookie.domain}")
        print(f"Path       : {cookie.path}")
        print(f"Secure     : {cookie.secure}")
        print(f"Expires    : {cookie.expires}")
        print(f"HttpOnly   : {cookie.has_nonstandard_attr('HttpOnly')}")
        print(f"SameSite   : {cookie.get_nonstandard_attr('SameSite')}")


def make_request(path="/"):
    url = urljoin(BASE_URL, path)

    print(f"\n[+] GET {url}")

    try:
        response = http_session.get(
            url,
            timeout=10,
            allow_redirects=True
        )

        print(f"[+] Status: {response.status_code}")
        print(f"[+] Final URL: {response.url}")

        # Inspect redirect chain
        if response.history:
            print("\nRedirect history:")

            for r in response.history:
                print(f"\n  {r.status_code} {r.url}")

                audit_response(r)

        # Inspect final response
        print("\nFinal response:")

        audit_response(response)

        print_cookies()

        return response

    except requests.RequestException as exc:
        print(f"[!] Request failed: {exc}")
        

if __name__ == "__main__":
    make_request("/")
    make_request("/dashboard.php")

    print("\n" + "=" * 65)
    print("COOKIE SECURITY SUMMARY")
    print("=" * 65)
    if findings:
        for finding in dict.fromkeys(findings):
            print(f"[!] {finding}")
    else:
        print("[OK] No missing Secure, HttpOnly, or SameSite attributes detected.")
