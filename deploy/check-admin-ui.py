"""从客户端验证部署地址下的管理台及其入口资源。"""
import argparse
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.styles = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type") == "module" and attrs.get("src"):
            self.scripts.append(attrs["src"])
        if tag == "link" and "stylesheet" in attrs.get("rel", "").split() and attrs.get("href"):
            self.styles.append(attrs["href"])


def http_origin(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("验收地址必须是 HTTP(S) 地址")
    port = parts.port
    return parts.scheme, parts.hostname, port if port is not None else (443 if parts.scheme == "https" else 80)


class SameOriginRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if http_origin(newurl) != http_origin(req.full_url):
            raise ValueError(f"拒绝跨源重定向：{newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(opener, url, types):
    with opener.open(url, timeout=15) as response:
        if response.status != 200 or response.headers.get_content_type() not in types:
            raise ValueError(f"{url} 返回 {response.status} {response.headers.get_content_type()}")
        body = response.read()
        if not body:
            raise ValueError(f"{url} 内容为空")
        return response.geturl(), body


def check(origin):
    page = origin.rstrip("/") + "/admin/"
    expected_origin = http_origin(page)
    opener = build_opener(SameOriginRedirect())
    page, html = fetch(opener, page, {"text/html"})
    assets = EntryAssets()
    assets.feed(html.decode("utf-8"))
    if not assets.scripts or not assets.styles:
        raise ValueError("管理台入口缺少模块脚本或样式表")
    for paths, types in [(assets.scripts, {"application/javascript", "text/javascript"}),
                         (assets.styles, {"text/css"})]:
        for path in paths:
            url = urljoin(page, path)
            if http_origin(url) != expected_origin:
                raise ValueError(f"入口引用了外部资源：{path}")
            fetch(opener, url, types)
    print(f"管理台验收通过 {page}（{len(assets.scripts)} 个脚本，{len(assets.styles)} 个样式表）")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="浏览器访问服务时使用的地址，如 http://127.0.0.1:8765")
    try:
        check(parser.parse_args().origin)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"管理台验收失败：{exc}\n")
