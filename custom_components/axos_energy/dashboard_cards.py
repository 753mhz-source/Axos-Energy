"""Gör om den fullständiga dashboarden till AXOS egna kort.

Dashboarden är ritad med tre vanliga tillägg (button-card, apexcharts-card och card-mod). AXOS har egna kort som
ritar samma sak (frontend/axos-dash.js), så här byts korttyperna ut och mallarna fylls i, så att inget behöver
installeras:

- custom:button-card     → custom:axos-tile-card  (mallarna i button_card_templates fylls i)
- custom:apexcharts-card → custom:axos-graph-card (mallarna i apexcharts_card_templates fylls i)
- card_mod på andra kort → custom:axos-style-card runt kortet
"""
from __future__ import annotations

import copy
from typing import Any


def _merge_tile(into: dict, src: dict) -> dict:
    """Sammanfogning som för rutorna: listor läggs efter varandra, senare värden vinner."""
    out = copy.deepcopy(into)
    for key, value in src.items():
        old = out.get(key)
        if isinstance(old, list) and isinstance(value, list):
            out[key] = old + copy.deepcopy(value)
        elif isinstance(old, dict) and isinstance(value, dict):
            out[key] = _merge_tile(old, value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _merge_graph(into: Any, src: Any) -> Any:
    """Sammanfogning som för diagrammen: listor slås ihop plats för plats."""
    if not isinstance(into, (dict, list)) or not isinstance(src, (dict, list)):
        return copy.deepcopy(src)
    out = copy.deepcopy(into)
    items = src.items() if isinstance(src, dict) else enumerate(src)
    for key, value in items:
        if isinstance(out, list):
            if key < len(out):
                out[key] = _merge_graph(out[key], value) if isinstance(out[key], (dict, list)) and isinstance(value, (dict, list)) else copy.deepcopy(value)
            else:
                out.append(copy.deepcopy(value))
        else:
            old = out.get(key)
            out[key] = _merge_graph(old, value) if isinstance(old, (dict, list)) and isinstance(value, (dict, list)) else copy.deepcopy(value)
    return out


def _tile(config: dict, templates: dict, extra: list[str]) -> dict:
    names = config.get("template")
    if not names:
        result = copy.deepcopy(config)
    else:
        result: dict = {}
        for name in names if isinstance(names, list) else [names]:
            if name not in templates:
                raise ValueError(f"Mallen {name} saknas")
            result = _merge_tile(result, _tile(templates[name], templates, extra))
        result = _merge_tile(result, config)
    if "extra_styles" in result:
        extra.append(result.pop("extra_styles"))
    result.pop("template", None)
    return result


def _graph(config: dict, templates: dict) -> dict:
    names = config.get("config_templates")
    if not names:
        return copy.deepcopy(config)
    result: dict = {}
    for name in names if isinstance(names, list) else [names]:
        if name not in templates:
            raise ValueError(f"Diagrammallen {name} saknas")
        result = _merge_graph(result, _graph(copy.deepcopy(templates[name]), templates))
    return _merge_graph(result, config)


def to_axos_cards(data: dict) -> dict:
    """Hela dashboarden med AXOS egna kort i stället för tilläggen."""
    tiles = data.get("button_card_templates") or {}
    graphs = data.get("apexcharts_card_templates") or {}

    def card(node: Any) -> Any:
        if isinstance(node, list):
            return [card(n) for n in node]
        if not isinstance(node, dict):
            return node
        kind = node.get("type")
        if kind == "custom:button-card":
            extra: list[str] = []
            out = _tile(node, tiles, extra)
            out["type"] = "custom:axos-tile-card"
            if extra:
                out["extra_styles"] = extra
            return out
        if kind == "custom:apexcharts-card":
            out = _graph(node, graphs)
            out.pop("config_templates", None)
            out["type"] = "custom:axos-graph-card"
            mod = out.pop("card_mod", None)
            if isinstance(mod, dict) and mod.get("style"):
                out["style"] = mod["style"]
            return out
        out = {k: card(v) for k, v in node.items()}
        if kind == "entity-filter" and isinstance(out.get("card"), dict) and out["card"].get("type") == "custom:axos-style-card":
            out["card"] = out["card"]["card"]   # stilen läggs på entity-filter och når kortet inuti
        mod = out.pop("card_mod", None) if kind else None
        if kind and isinstance(mod, dict) and mod.get("style"):
            inner = out
            return {"type": "custom:axos-style-card", "style": mod["style"], "card": inner}
        return out

    def text(node: Any) -> Any:
        # Kod i dashboarden som känner igen diagrammen på elementets namn.
        if isinstance(node, list):
            return [text(n) for n in node]
        if isinstance(node, dict):
            return {k: text(v) for k, v in node.items()}
        if isinstance(node, str) and "'apexcharts-card'" in node:
            return node.replace("el.tagName.toLowerCase() === 'apexcharts-card'",
                                "['apexcharts-card', 'axos-graph-card'].includes(el.tagName.toLowerCase())")
        return node

    result = {k: v for k, v in data.items() if k not in ("button_card_templates", "apexcharts_card_templates")}
    result["views"] = text(card(data.get("views") or []))
    return result
