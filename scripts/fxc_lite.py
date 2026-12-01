"""fxc_lite.py: `fxc /T fx_2_0 <in.fx> /Fo <out.fxb>` without the Windows SDK.

Calls D3DCompileFromFile in the d3dcompiler_47.dll that ships with Windows 10/11 (System32), with fxc's default
flags. Run it with a WINDOWS Python (from WSL: py.exe), with Windows paths:
    py.exe fxc_lite.py <in.fx> <out.fxb> [flags1]
Measured 2026-11-30: all 17 of Cloudberry Kingdom's shaders compile byte-identical to fxc.exe's output.
The include next to the .fx (RootEffect.fx) is found by the standard file include handler.
"""
import ctypes, sys
from ctypes import wintypes as w
d3d = ctypes.WinDLL(r"C:\Windows\System32\d3dcompiler_47.dll")

# ID3DBlob vtable: QueryInterface, AddRef, Release, GetBufferPointer, GetBufferSize
def blob_bytes(p):
    vt = ctypes.cast(ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    getptr = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)(vt[3])
    getsize = ctypes.WINFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p)(vt[4])
    return ctypes.string_at(getptr(p), getsize(p))

f = d3d.D3DCompileFromFile
f.argtypes = [w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint, ctypes.c_uint,
              ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)]
f.restype = ctypes.c_long
code, err = ctypes.c_void_p(), ctypes.c_void_p()
flags1 = int(sys.argv[3], 0) if len(sys.argv) > 3 else 0
hr = f(sys.argv[1], None, ctypes.c_void_p(1), None, b"fx_2_0", flags1, 0, ctypes.byref(code), ctypes.byref(err))
if err.value:
    sys.stderr.write(blob_bytes(err.value).decode("utf-8", "replace"))
if hr < 0:
    sys.exit(f"D3DCompileFromFile failed: 0x{hr & 0xffffffff:08x}")
open(sys.argv[2], "wb").write(blob_bytes(code.value))
