"""Interpret the constraints used by library.schema.json and check relations."""

import json
import re

from . import DATA
from .storage import INBOX


SCHEMA = json.loads((DATA / "library.schema.json").read_text(encoding="utf-8"))
TYPES = {"object": dict, "array": list, "integer": int, "string": str}
KEYWORDS = set("""
    $schema title description definitions $ref allOf type const enum pattern
    minimum maximum minItems minProperties uniqueItems items required
    propertyNames properties additionalProperties
""".split())


def validate_shape(value, rule=SCHEMA, location="$"):
    """Validate the v1 subset of Draft 7. Reject unknown constraints."""
    if unknown := rule.keys() - KEYWORDS:
        raise ValueError(f"未知 Schema 约束 {unknown}")
    if "$ref" in rule:
        target = SCHEMA["definitions"][rule["$ref"].split("/")[-1]]
        return validate_shape(value, target, location)
    for child in rule.get("allOf", []):
        validate_shape(value, child, location)
    if "type" in rule and type(value) is not TYPES[rule["type"]]:
        raise ValueError(f"{location} 类型应为 {rule['type']}")
    if "const" in rule and (type(value) is not type(rule["const"])
                             or value != rule["const"]):
        raise ValueError(f"{location} 不支持此版本")
    if "enum" in rule and value not in rule["enum"]:
        raise ValueError(f"{location} 应为 {rule['enum']} 之一")
    if "pattern" in rule and not re.search(rule["pattern"], value):
        raise ValueError(f"{location} 格式错误 {value!r}")
    if isinstance(value, int) and not (
            rule.get("minimum", value) <= value <= rule.get("maximum", value)):
        raise ValueError(f"{location} 超出范围")
    if isinstance(value, list):
        if len(value) < rule.get("minItems", 0):
            raise ValueError(f"{location} 列表为空")
        if rule.get("uniqueItems") and len({
                json.dumps(item, sort_keys=True) for item in value}) != len(value):
            raise ValueError(f"{location} 元素重复")
        for i, item in enumerate(value):
            validate_shape(item, rule["items"], f"{location}[{i}]")
    if isinstance(value, dict):
        if len(value) < rule.get("minProperties", 0):
            raise ValueError(f"{location} 不能为空")
        if missing := set(rule.get("required", [])) - value.keys():
            raise ValueError(f"{location} 缺少字段 {missing}")
        for key, item in value.items():
            if "propertyNames" in rule:
                validate_shape(key, rule["propertyNames"], location)
            sub = rule["properties"].get(key) if "properties" in rule else None
            if sub is None:
                sub = rule.get("additionalProperties", False)
            if sub is False:
                raise ValueError(f"{location} 未知字段 {key}")
            validate_shape(item, sub, f"{location}.{key}")


def validate(storage, data):
    """Check ownership and paths independently of files being available."""
    validate_shape(data)
    ids = set()
    paths = set()

    def reserve(name):
        key = str(storage.path(name).resolve()).casefold()
        if key in paths:
            raise ValueError(f"目录或文件路径重复 {name}")
        paths.add(key)

    for key, folder in data["collections"].items():
        if folder.casefold() == INBOX.casefold():
            raise ValueError("收件箱不可用作分类")
        if re.match(r"^\d\d_", folder) and not folder.startswith(key + "_"):
            raise ValueError(f"分类编号不符 {folder}")
        reserve(folder)
    for paper in data["papers"]:
        if paper["id"] in ids:
            raise ValueError(f"论文 ID 重复 {paper['id']}")
        ids.add(paper["id"])
        if paper["collection"] not in data["collections"]:
            raise ValueError(f"论文 {paper['id']} 的主分类不存在")
        for entry in paper["files"]:
            reserve(entry["path"])
    for note in data["notes"]:
        reserve(note["path"])
        if missing := set(note["paper_ids"]) - ids:
            raise ValueError(f"笔记引用不存在 {missing}")
