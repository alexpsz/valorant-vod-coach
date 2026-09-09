"""Versioned offline pick lists, never a claim about a recording's game patch."""

def catalog():
    maps = [
        ("SUMMIT", "天枢云阙"), ("CORRODE", "盐海矿镇"), ("ABYSS", "幽邃地窟"),
        ("SUNSET", "日落之城"), ("LOTUS", "莲华古城"), ("PEARL", "深海明珠"),
        ("FRACTURE", "裂变峡谷"), ("BREEZE", "微风岛屿"), ("ICEBOX", "森寒冬港"),
        ("ASCENT", "亚海悬城"), ("SPLIT", "霓虹町"), ("HAVEN", "隐世修所"), ("BIND", "源工重镇"),
    ]
    agents = [
        ("ASTRA", "星礈"), ("BREACH", "铁臂"), ("BRIMSTONE", "炼狱"), ("CHAMBER", "尚勃勒"),
        ("CLOVE", "暮蝶"), ("CYPHER", "零"), ("DEADLOCK", "钢锁"), ("FADE", "黑梦"),
        ("GEKKO", "盖可"), ("HARBOR", "海神"), ("ISO", "壹决"), ("JETT", "捷风"),
        ("KAYO", "KAY/O"), ("KILLJOY", "奇乐"), ("MIKS", "MIKS"), ("NEON", "霓虹"),
        ("OMEN", "幽影"), ("PHOENIX", "不死鸟"), ("RAZE", "雷兹"), ("REYNA", "芮娜"),
        ("SAGE", "贤者"), ("SKYE", "斯凯"), ("SOVA", "猎枭"), ("TEJO", "钛狐"),
        ("VETO", "VETO"), ("VIPER", "蝰蛇"), ("VYSE", "维斯"), ("WAYLAY", "幻棱"), ("YORU", "夜露"),
    ]
    return {"version": "offline-catalog.2026-09-05", "checked_at": "2026-09-05",
            "sources": ["https://playvalorant.com/en-gb/maps/", "https://playvalorant.com/tr-tr/agents/"],
            "scope": "Official IDs checked; editable display labels; not a recording patch or competitive rotation claim",
            "maps": [{"id": key, "name": name} for key, name in maps],
            "agents": [{"id": key, "name": name} for key, name in agents]}
