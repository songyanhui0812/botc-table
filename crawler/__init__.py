"""钟楼百科（血染钟楼）爬虫。

    from crawler import Crawler, WikiClient

    client = WikiClient(delay=0.5, cache_dir=".cache")
    crawler = Crawler(client, out_dir="data")
    discovered, _ = crawler.discover()
    roles = crawler.crawl_roles(discovered["names"], discovered["targets"])
"""

from .client import WikiClient, WikiError
from .pipeline import Crawler

__all__ = ["WikiClient", "WikiError", "Crawler"]
__version__ = "0.1.0"
