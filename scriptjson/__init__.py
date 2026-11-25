"""剧本 JSON 导入器：把网盘里的 2000 份剧本变成结构化数据。"""

from .importer import import_dir, load_wiki_roles, parse_script, write_outputs

__all__ = ["import_dir", "parse_script", "write_outputs", "load_wiki_roles"]
