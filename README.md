# tdx-dll-bridge — 在 Python 中直调通达信 TDX DLL 插件

把通达信插件 DLL 的信号接回 Python 管线: 回测、批量扫描、ML 特征, 与实盘选股共用同一套信号口径。

## 为什么

通达信公式引擎里 `TDXDLL3(37, HIGH, LOW, 1)` 一行就能拿到 DLL 缠论买卖点, 但信号出不了通达信。
常见替代 (重写 Python 版缠论引擎) 会引入近似偏差 —— 我们实测同一策略"近似引擎回测"与
"DLL 真信号回测"的信号密度差 **25~45 倍**, 13 年回测从 +557% 塌缩到 +12%~+98%
(详见 [research/signal_engine_compare.md](research/signal_engine_compare.md))。

直调 DLL 是唯一口径对齐手段。

## 快速开始

无第三方依赖 (Python 3.10+, Windows x64, NumPy 可选):

```python
from tdx_dll_bridge import TdxPlugin, resolve_band

# band 号 -> DLL 文件 (通达信 T0002/dlls/dlls.ini 里的绑定关系)
dll = resolve_band(r'<通达信目录>/T0002/dlls/dlls.ini', band=3)
p = TdxPlugin(dll)
print(sorted(p.marks))          # 该插件注册的所有功能号

# chanlun-engine: 大二买标记 (公式 TDXDLL3(37, HIGH, LOW, 1) 的等价调用)
out = p.markers(high, low, mode=1)
bars = [i for i, v in enumerate(out) if v > 0]

# rust-chan: 端点买卖点编码 (公式 TDXDLL2(2, HIGH, LOW, 2410) 的等价调用)
sig = p.sig(high, low, mode_word=2410)
```

`high`/`low` 接受 list / numpy array / pandas Series; 请使用**前复权**数据
(未复权数据下缠论结构信号会因除权跳空而灭绝, 见研究文档第三节)。

## 已验证兼容

| 插件 | 出处 | 状态 |
|---|---|---|
| chanlun-engine (Rust, 5 参数签名) | [chanlunym666/chanlun-engine](https://github.com/chanlunym666/chanlun-engine) (MIT) | 开箱即用 |
| rust-chan (Rust, 11 参数签名) | [chan2zen/rust-chan](https://github.com/chan2zen/rust-chan) | 开箱即用 |
| 其他 RegisterTdxFunc 协议插件 | — | 注册表布局自动探测 |

本仓库**不含**任何 DLL 二进制; 请从上游项目获取并按其文档绑定槽位
(`<通达信目录>/T0002/dlls/dlls.ini` 的 `bandN=`)。

## formulas/ — 公式集 (MIT, 修改自 chanlun-engine 官方公式)

| 文件 | 用途 |
|---|---|
| `缠论主图公式-CE完整版.txt` | 主图指标: 笔/段/大段/高级段 + 全部买卖点标记 + 大段中枢 + 三级轨道。修正官方原文 4 处赋值行带画线属性的语法错误 |
| `CE二三卖选股公式.txt` | 条件选股: 大二卖/大三卖 2 日窗 (配合策略卖出通道) |

在通达信粘贴建公式前, 先确认 DLL 已绑定; 条件选股勾选"前复权数据"。

## research/

* [signal_engine_compare.md](research/signal_engine_compare.md) — 三个引擎的密度/口径/回测对照实验 (2026-12-29)

## 致谢与出处

* [chanlunym666/chanlun-engine](https://github.com/chanlunym666/chanlun-engine) — 缠论指标引擎 (MIT), formulas/ 的基础
* [chan2zen/rust-chan](https://github.com/chan2zen/rust-chan) — Rust 缠论通达信插件 (实测引擎之一)
* 通达信插件协议 (RegisterTdxFunc) 的逆向细节来自对上述开源插件的观察

## License

MIT (见 [LICENSE](LICENSE)); 第三方组件归属见 [NOTICE](NOTICE)。

## 免责

仅供技术研究。输出为上游插件的原始计算结果, 不构成投资建议。
