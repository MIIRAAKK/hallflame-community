"""Windows CurrentUser DPAPI, byte pipes only. Matches ProtectedData with null entropy."""
import ctypes as c
from ctypes import wintypes as w
import sys


class Blob(c.Structure):
    _fields_ = (("cbData",w.DWORD),("pbData",c.c_void_p))


def main(mode):
    source=sys.stdin.buffer.read(8*1024*1024+1)
    if mode not in ("encrypt","decrypt") or not 0<len(source)<=8*1024*1024:
        return 2
    data=c.create_string_buffer(source)
    in_blob=Blob(len(source),c.addressof(data))
    out_blob=Blob()
    crypt=c.WinDLL("crypt32",winmode=0x800)
    kernel=c.WinDLL("kernel32",winmode=0x800)
    kernel.LocalFree.argtypes=[c.c_void_p]
    kernel.LocalFree.restype=c.c_void_p
    fn=crypt.CryptProtectData if mode=="encrypt" else crypt.CryptUnprotectData
    fn.argtypes=(c.POINTER(Blob),c.c_void_p,c.POINTER(Blob),c.c_void_p,c.c_void_p,w.DWORD,c.POINTER(Blob))
    fn.restype=w.BOOL
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. Deliberately never set LOCAL_MACHINE.
        if not fn(c.byref(in_blob),None,None,None,None,1,c.byref(out_blob)):
            return 3
        sys.stdout.buffer.write(c.string_at(out_blob.pbData,out_blob.cbData))
        sys.stdout.buffer.flush()
        return 0
    finally:
        c.memset(c.addressof(data),0,len(source))
        if out_blob.pbData:
            c.memset(out_blob.pbData,0,out_blob.cbData)
            kernel.LocalFree(out_blob.pbData)


if __name__=="__main__":
    try: result=main(sys.argv[1])
    except Exception: result=4
    sys.exit(result)
