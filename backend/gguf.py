"""Read selected GGUF header metadata without loading model tensors."""
from pathlib import Path
import struct

_READ_BLOCK=64*1024

def file_identity(value):
    if not value:return None
    try:
        p=Path(value)
        st=p.stat()
        return (str(p),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    except OSError:return None

def read_metadata(identity,wanted):
    # Read the GGUF metadata only, never tensor data or load model weights.
    if identity is None:return {}
    sizes={0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
    limit=min(identity[3],256*1024*1024)
    result={}
    try:
        with open(identity[0],'rb') as f:
            position=0
            block_start=0
            block=b''

            def offset(n):
                nonlocal position,block_start,block
                end=position+n
                if n<0 or end>limit:raise ValueError('Invalid metadata size')
                index=position-block_start
                if index+n>len(block):
                    f.seek(position)
                    block_start=position
                    block=f.read(min(limit-position,max(_READ_BLOCK,n)))
                    if len(block)<n:raise ValueError('Truncated GGUF')
                    index=0
                position=end
                return index

            def read(n):
                index=offset(n)
                return block[index:index+n]

            def u32():
                index=offset(4)
                return struct.unpack_from('<I',block,index)[0]

            def u64():
                index=offset(8)
                return struct.unpack_from('<Q',block,index)[0]

            def skip(n):
                nonlocal position
                position+=n
                if n<0 or position>limit:raise ValueError('Invalid metadata size')
            def string(keep=False):
                n=u64()
                if keep:
                    if n>4*1024*1024:raise ValueError('Oversized metadata string')
                    return read(n).decode('utf-8','replace')
                skip(n)
            def value(t,keep=False):
                if t==8:return string(keep)
                if t==9:
                    item=u32();n=u64()
                    if n>8_000_000 or item==9:raise ValueError('Invalid metadata array')
                    if item in sizes:skip(n*sizes[item])
                    elif item==8:
                        for _ in range(n):skip(u64())
                    else:raise ValueError('Unknown metadata array type')
                    return None
                if t not in sizes:raise ValueError('Unknown metadata type')
                if keep and t==7:return bool(read(1)[0])
                if keep and t==4:return u32()
                if keep and t==5:return struct.unpack('<i',read(4))[0]
                skip(sizes[t])
            if read(4)!=b'GGUF' or u32() not in (2,3):return {}
            u64();count=u64()
            if count>100_000:return {}
            for _ in range(count):
                key=string(True)
                keep=wanted(key)
                t=u32()
                v=value(t,keep)
                if keep and v is not None:result[key]=v
    except (OSError,ValueError,struct.error):
        return {}
    return result
