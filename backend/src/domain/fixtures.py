SAMPLE = {
    "repair_ticket": "WT-4827",
    "components": [
        {"code": "RX-70", "label": "黑匣子剧场 70 号接收器", "category": "receiver"},
        {"code": "RX-71", "label": "黑匣子剧场 71 号接收器", "category": "receiver"},
        {"code": "MOD-DSP", "label": "解码测量模块", "category": "module"},
        {"code": "MOD-LOOP", "label": "感应换板模块", "category": "module"},
        {"code": "PCB-42", "label": "湿损接收电路板", "category": "part"},
        {"code": "ANT-09", "label": "机壳线圈", "category": "part"},
    ],
    "baseline": [
        {"parent": "RX-70", "child": "MOD-DSP"},
        {"parent": "RX-70", "child": "MOD-LOOP"},
        {"parent": "RX-71", "child": "MOD-LOOP"},
        {"parent": "MOD-DSP", "child": "PCB-42"},
        {"parent": "MOD-LOOP", "child": "ANT-09"},
    ],
    "adjustments": [
        {"action": "add", "parent": "MOD-LOOP", "child": "PCB-42"},
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
        {"action": "add", "parent": "PCB-42", "child": "RX-70"},
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
    ],
    "suspect": "PCB-42",
}
