# -*- coding: utf-8 -*-
"""tdx_dll_bridge -- 在 Python 中直调通达信 TDX DLL 插件 (Windows x64)

通达信公式引擎通过 TDXDLL1/2/.../8(N, A, B, C, P1..P6) 调用插件 DLL,
但插件信号通常只能留在通达信里。本库解析插件的函数注册表并按通达信
调用约定直接调用任意功能号, 让 DLL 缠论/指标信号回到 Python/NumPy
管线 -- 可用于回测、批量扫描、机器学习特征等场景。

已验证兼容 (2026-12):
  * chanlunym666/chanlun-engine   (MIT, Rust, 5 参数签名)   https://github.com/chanlunym666/chanlun-engine
  * rust-chan v2.0.1              (Rust, 11 参数标准签名)
其他遵循通达信插件协议 (RegisterTdxFunc) 的 64 位 DLL 同样适用。

用法:
    from tdx_dll_bridge import TdxPlugin
    # band 号与 dll 文件的绑定关系在通达信 T0002/dlls/dlls.ini
    p = TdxPlugin(r'<TDX_HOME>/T0002/dlls/slzs_chanlun.dll')
    # chanlun-engine: TDXDLL3(37, HIGH, LOW, 1) => 37 号功能, mode=1
    out = p.call(37, high, low, scalars=[1])        # -> list[float], >0 为信号
    # rust-chan:    TDXDLL2(2, HIGH, LOW, 2010+400)
    out = p.call(2, high, low, scalars=[2410])

要点:
  * 注册表布局自动探测: packed(1) 10 字节/项 与 自然对齐 16 字节/项
  * 函数签名统一按 11 参数调用; 5 参数函数按 x64 调用约定只读前 5 个, 多传无害
  * 常数参数按通达信语义铺成常数序列
  * 仅支持 Windows 64 位 + 64 位 DLL (通达信 64 位插件)

免责: 本库仅实现插件调用协议, 不含任何交易逻辑; 输出为通达信插件
的原始计算结果, 不构成投资建议。
"""
from __future__ import annotations

import ctypes
import os
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

__all__ = ["TdxPlugin", "resolve_band"]
_U16 = ctypes.c_ushort
_F32P = ctypes.POINTER(ctypes.c_float)
# 通达信插件函数约定: (int DataLen, float* pOUT, float* a, float* b, float* c,
#                      float* p1..p6)
_CALL = ctypes.CFUNCTYPE(None, ctypes.c_int, *([_F32P] * 10))


def resolve_band(ini_path: str, band: int) -> str:
    """从通达信 dlls.ini 解析 band 号 -> DLL 文件名。

    ini 形如 [BAND] / band3=slzs_chanlun_v12.dll。
    """
    section = False
    want = "band%d" % band
    with open(ini_path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if s.startswith("["):
                section = s.lower().startswith("[band")
                continue
            if section and "=" in s:
                k, v = s.split("=", 1)
                if k.strip().lower() == want:
                    return os.path.join(os.path.dirname(ini_path), v.strip())
    raise KeyError("band%d not found in %s" % (band, ini_path))


def _parse_registry(base: int, size: int, raw: bytes) -> Dict[int, int]:
    """解析 RegisterTdxFunc 写出的 PluginTCalcFuncInfo 表。

    两种已知布局:
      packed(1):  [u16 mark][u64 ptr]  10 字节/项 (Rust #[repr(C, packed(1))])
      自然对齐:   [u16 mark][pad 6][u64 ptr] 16 字节/项 (C 官方头文件)
    以 "指针落在 DLL 模块地址区间内" 为判据自动选择。
    """
    def ok(ptr: int) -> bool:
        return base <= ptr < base + max(size, 0x1000)

    for layout in (10, 16):
        items: List[tuple] = []
        off = 0
        while off + layout <= len(raw):
            mark = struct.unpack_from("<H", raw, off)[0]
            if mark == 0:
                break
            poff = off + (2 if layout == 10 else 8)
            ptr = struct.unpack_from("<Q", raw, poff)[0]
            if not ok(ptr):
                items = []
                break
            items.append((mark, ptr))
            off += layout
        if items:
            return dict(items)
    raise ValueError("cannot parse plugin registry (unknown layout)")


class TdxPlugin:
    """一个已加载的通达信 64 位插件。

    Attributes:
        marks: {功能号: 已加载函数地址} (注册表快照)
    """

    def __init__(self, dll_path: str):
        self.dll_path = os.path.abspath(dll_path)
        self._dll = ctypes.CDLL(self.dll_path)
        self._dll.RegisterTdxFunc.restype = ctypes.c_bool
        self._dll.RegisterTdxFunc.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        pp = ctypes.c_void_p()
        if not self._dll.RegisterTdxFunc(ctypes.byref(pp)) or not pp.value:
            raise RuntimeError("RegisterTdxFunc failed: %s" % self.dll_path)
        base = ctypes.cast(self._dll._handle, ctypes.c_void_p).value or 0
        raw = bytes((ctypes.c_ubyte * 4096).from_address(pp.value))
        table = _parse_registry(base, 0x1000000, raw)
        self.marks: Dict[int, int] = table
        self._fns: Dict[int, _CALL] = {}

    # -- 内部 -------------------------------------------------------------
    def _fn(self, mark: int) -> _CALL:
        if mark not in self.marks:
            raise KeyError("func mark %d not registered (have: %s)"
                           % (mark, sorted(self.marks)))
        if mark not in self._fns:
            self._fns[mark] = _CALL(self.marks[mark])
        return self._fns[mark]

    @staticmethod
    def _as_f32a(values) -> ctypes.Array:
        if hasattr(values, "tolist"):        # numpy array / pandas Series
            values = values.tolist()
        return (ctypes.c_float * len(values))(*[float(v) for v in values])

    # -- 通用调用 ----------------------------------------------------------
    def call(self, mark: int, a: Sequence[float], b: Sequence[float],
             scalars: Optional[Sequence[float]] = None,
             extra: Optional[Sequence[Sequence[float]]] = None) -> List[float]:
        """调用功能号 mark, 返回逐 bar 输出。

        a, b          : 两个主输入序列 (通达信公式里通常是 HIGH, LOW;
                         也有插件用 CLOSE 等, 与公式 TDXDLLx 参数 2/3 对应)
        scalars       : 参数 4..N 中的常数序列 (如 mode/N), 各自动铺成长度序列;
                         与公式 TDXDLLx 的第 4 个及以后的参数一一对应
        extra         : 需要传非常数序列时的补充输入 (对应 P1..P6, 少用)
        """
        n = len(a)
        if len(b) != n:
            raise ValueError("a/b length mismatch: %d vs %d" % (len(a), len(b)))
        scalars = list(scalars or [])
        extra = list(extra or [])
        if len(scalars) + len(extra) > 7:
            raise ValueError("at most 7 additional params (c + p1..p6)")
        slots: List[Optional[ctypes.Array]] = []
        for s in scalars:
            slots.append((ctypes.c_float * n)(*[float(s)] * n))
        for e in extra:
            slots.append(self._as_f32a(e))
        while len(slots) < 7:
            slots.append(None)
        ha = self._as_f32a(a)
        la = self._as_f32a(b)
        out = (ctypes.c_float * n)()
        fn = self._fn(mark)
        fn(n, out, ha, la, slots[0], slots[1], slots[2],
           slots[3], slots[4], slots[5], slots[6])
        return list(out)

    # -- 便捷封装 ----------------------------------------------------------
    def markers(self, high, low, mode: int) -> List[float]:
        """chanlun-engine 37 号: 大段买卖点标记价格 (>0 为信号)。

        mode: 1=大二买 2=大二卖 3=大三买 4=大三卖
              5..8=大2+1~4买 9..12=大2+1~4卖 13=大一买 14=大一卖
        """
        return self.call(37, high, low, scalars=[mode])

    def sig(self, high, low, mode_word: int) -> List[int]:
        """rust-chan 2 号: 端点买卖点编码 (0 = 无信号)。

        mode_word = MODE + M_SIG, 例如默认参数 (BI_QK=0, CIGAO=1,
        PIVOT=1) 下 MODE=2010, M_SIG=400 -> 2410。
        编码: 1=一买 -1=一卖 2=二买 3=三买 -2=二卖 -3=三卖 23=二三买合并
              -23=二三卖合并
        """
        return [int(v) for v in self.call(2, high, low, scalars=[mode_word])]
