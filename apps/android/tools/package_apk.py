"""Reuse verified model and runtime payloads from the existing APK on local rebuilds."""
import hashlib
import json
import shutil
import struct
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

build=Path('build')
previous=Path('dist/etra-0.5.2-test.apk')
payload=json.loads(Path('tools/payload.json').read_text(encoding='utf8'))
out=build/'unpacked.apk'

def content(name):
    if name.startswith('assets/') and Path(name).exists():
        return Path(name).read_bytes()
    if name.startswith('lib/') and (build/'ort.aar').exists():
        with ZipFile(build/'ort.aar') as archive:
            return archive.read(name.replace('lib/','jni/'))
    if not previous.exists():
        raise FileNotFoundError('Missing model or library. See README.md for full resource generation.')
    with ZipFile(previous) as old:
        data=old.read(name)
    return data

def dictionary_index(data):
    # Keep first words and their block offsets together, without faulting in
    # a page of dictionary data for every block on the first lookup.
    count,=struct.unpack_from('>I',data)
    index=bytearray(data[:4])
    pos=4
    for _ in range(count):
        length,=struct.unpack_from('>H',data,pos)
        end=pos+2+length
        index.extend(data[pos:end])
        index.extend(struct.pack('>I',end))
        size,=struct.unpack_from('>I',data,end)
        pos=end+4+size
    if pos!=len(data):
        raise ValueError('Invalid dictionary size')
    return index

def vocabulary_index(data):
    # Java string hashes use UTF-16 code units. Resolve duplicates in the
    # same order as the original HashMap, retaining the last active ID.
    offsets=[]
    active={}
    pos=0
    while pos<len(data):
        offsets.append(pos)
        length,score=struct.unpack_from('>Hf',data,pos)
        if score>-900:
            key=data[pos+6:pos+6+length].decode('utf8').encode('utf-16-be')
            active[key]=len(offsets)
        pos+=6+length
    if pos!=len(data) or len(offsets)!=65001:
        raise ValueError('Invalid SentencePiece vocabulary')
    # Open addressing, one 32-bit entry per slot. High 16 bits filter hash
    # collisions, low 16 bits store ID+1 (zero marks an unused slot).
    slots=[0]*65536
    for key,number in active.items():
        h=0
        for ch, in struct.iter_unpack('>H',key):
            h=(31*h+ch)&0xffffffff
        slot=(h^(h>>16))&65535
        while slots[slot]:
            slot=(slot+1)&65535
        slots[slot]=(h&0xffff0000)|number
    longest=max(map(len,active))//2
    return struct.pack('>I65001I65536I',longest,*offsets,*slots)

shutil.copyfile(build/'resources.apk',out)
with ZipFile(out,'a') as apk:
    apk.write(build/'dex/classes.dex','classes.dex',compress_type=ZIP_DEFLATED)
    for f in sorted(Path('assets').glob('*.txt')):
        apk.write(f,f.as_posix(),compress_type=ZIP_STORED)
    for name,digest in payload.items():
        compression=ZIP_DEFLATED if name.startswith('lib/') else ZIP_STORED
        data=content(name)
        if hashlib.sha256(data).hexdigest()!=digest:
            raise ValueError('Unexpected payload, check model and tool versions: '+name)
        apk.writestr(name,data,compress_type=compression,compresslevel=4)
        if name=='assets/dict.dat':
            apk.writestr('assets/dict.idx',dictionary_index(data),compress_type=ZIP_STORED)
        elif name=='assets/pieces.dat':
            apk.writestr('assets/pieces.idx',vocabulary_index(data),compress_type=ZIP_STORED)
        del data
