"""Read the public Telegram channel preview without an account or API credentials."""
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urlencode, urlsplit
from .sources import read_with_connection_retry


class _Preview(HTMLParser):
    def __init__(self, channel):
        super().__init__(convert_charrefs=True)
        self.channel = channel.lower()
        self.posts = []
        self.post = None
        self.depth = 0
        self.text_depth = None
        self.wrapper_depth = None
        self.saw_history = False
        self.older_page = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "a" and "tme_messages_more" in classes and attrs.get("data-before", "").isdigit():
            path = urlsplit(attrs.get("href") or "")
            params = parse_qs(path.query)
            if (not path.netloc and path.path.lower() == "/s/"+self.channel
                    and params.get("before") == [attrs["data-before"]]):
                self.older_page = (params.get("q", [""])[0], int(attrs["data-before"]))
        if "tgme_channel_history" in classes:
            self.saw_history = True
        if tag == "div":
            self.depth += 1
        if tag == "div" and "tgme_widget_message_wrap" in classes:
            self.wrapper_depth = self.depth
        path = (attrs.get("data-post") or "").split("/")
        if "tgme_widget_message" in classes and len(path) == 2 and path[0].lower() == self.channel and path[1].isdigit():
            self.post = dict(id=path[1], channel=path[0], url="https://t.me/"+"/".join(path),
                             date="", quote="", links=[], edited=False)
            self.post_depth = self.wrapper_depth or self.depth
            self.parts = []
        if self.post is None:
            return
        if "tgme_widget_message_text" in classes:
            self.text_depth = self.depth
        if tag == "time" and attrs.get("datetime"):
            self.post["date"] = attrs["datetime"]
        if any("edit" in cls for cls in classes):
            self.post["edited"] = True
        if tag == "br" and self.text_depth is not None:
            self.parts.append("\n")
        if tag == "a" and (self.text_depth is not None or "tgme_widget_message_inline_button" in classes):
            link = attrs.get("href") or ""
            parsed = urlsplit(link)
            if parsed.scheme in ("https", "http") and parsed.hostname and link not in self.post["links"]:
                self.post["links"].append(link)

    def handle_endtag(self, tag):
        if tag != "div":
            return
        if self.post is not None:
            if self.depth == self.text_depth:
                self.text_depth = None
            if self.depth == self.post_depth:
                self.post["quote"] = "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())
                self.posts.append(self.post)
                self.post = None
        if self.depth == self.wrapper_depth:
            self.wrapper_depth = None
        self.depth -= 1

    def handle_data(self, data):
        if self.text_depth is not None:
            self.parts.append(data)
        elif self.post is not None and data.strip().lower() in ("edited", "изменено"):
            self.post["edited"] = True


def read_channel(reader, channel, query=None):
    if not re.fullmatch(r"[a-zA-Z0-9_]+", channel):
        raise ValueError("Некорректное имя канала Telegram")
    base = "https://t.me/s/"+channel
    params = {"q": query} if query else {}
    posts = {}
    while True:
        parser = _Preview(channel)
        url = base + ("?" + urlencode(params) if params else "")
        parser.feed(read_with_connection_retry(reader, url).decode("utf-8"))
        parser.close()
        if not parser.saw_history or any(not p["date"] for p in parser.posts):
            raise ValueError("Публичная лента Telegram недоступна или её разметка изменилась")
        for post in parser.posts:
            posts.setdefault(post["id"], post)
        if not query or not parser.older_page or parser.older_page[0] != query:
            break
        cursor = parser.older_page[1]
        if "before" in params and cursor >= params["before"]:
            break
        params["before"] = cursor
    return list(posts.values())


def read_post(reader, channel, number):
    """Some public channels expose a single post through the official widget only."""
    if not re.fullmatch(r"[a-zA-Z0-9_]+", channel) or not re.fullmatch(r"[0-9]+", number):
        raise ValueError("Некорректная ссылка на пост Telegram")
    route = channel + "/" + number
    error = None
    for url in ("https://t.me/s/" + route, "https://t.me/" + route + "?embed=1&mode=tme"):
        try:
            data = reader(url)
        except OSError as exc:
            error = exc
            continue
        parser = _Preview(channel)
        parser.feed(data.decode("utf-8", "replace"))
        parser.close()
        post = next((p for p in parser.posts if p["id"] == number and p["date"] and p["quote"]), None)
        if post:
            return post
    if error is not None:
        raise error
    return None
