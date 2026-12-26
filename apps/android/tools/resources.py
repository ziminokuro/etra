"""Generate local-only dictionary, OCR assets, and vocabulary."""
import hashlib, importlib.util, json, re, shutil, sqlite3, struct, zlib
from pathlib import Path
import onnxruntime as rt
import sentencepiece as sp

root = Path(__file__).resolve().parents[1]
assets,build = root/'assets',root/'build'
assets.mkdir(exist_ok=True)
backend=root.parents[1]/'services'/'backend'
dictionary=backend/'data'/'ecdict.db'
if not dictionary.is_file():
    dictionary=build/'ecdict.db'
if not dictionary.is_file():
    raise FileNotFoundError('Run tools/fetch.py first to prepare ECDICT.')

models = Path(importlib.util.find_spec('rapidocr').origin).parent/'models'
for part in ('det','rec'):
    src=build/'english.onnx' if part=='rec' else models/'ch_PP-OCRv4_det_mobile.onnx'
    dest=assets/f'{part}.onnx'
    shutil.copyfile(src,dest)
    if part=='rec':
        s=rt.InferenceSession(str(src),providers=['CPUExecutionProvider'])
        chars=s.get_modelmeta().custom_metadata_map['character'].splitlines()
        if len(chars)==s.get_outputs()[0].shape[-1]-2: chars.append(' ')
        assert len(chars)==s.get_outputs()[0].shape[-1]-1
        (assets/'chars.txt').write_text('\n'.join(chars)+'\n',encoding='utf8',newline='\n')
v=json.loads((build/'vocab.json').read_text(encoding='utf8'))
proto=(build/'source.spm').read_bytes()
assert hashlib.sha256(proto).hexdigest()=='5775ddc9e3ff2fae91554da56468ad35ff56edaba870fea74447bc7234bfdaa8'
model=sp.SentencePieceProcessor(model_proto=proto)
with (assets/'pieces.dat').open('wb') as f:
    for t in sorted(v,key=v.get):
        b=t.encode('utf8')
        k=model.piece_to_id(t)
        score=model.get_score(k) if k>2 and model.id_to_piece(k)==t else -999
        f.write(struct.pack('>Hf',len(b),score)+b)

conn=sqlite3.connect(dictionary.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
rows={}
for word,phone,tr in conn.execute('SELECT word,phonetic,translation FROM stardict NOT INDEXED WHERE bnc>0 OR frq>0 OR collins>0 OR length(tag)>0 OR oxford>0 OR (phonetic IS NOT NULL AND length(phonetic)>1 AND length(word)<=12)'):
    k=word.strip().lower()
    if not re.fullmatch(r"[a-z][a-z'-]{0,32}",k) or not tr or not re.search('[\u3400-\u9fff]',tr):continue
    tr=tr.replace('\x0f','\n').replace('\r','').replace('\t',' ').strip()[:460]
    row=(('/'+phone.strip()+'/  ' if phone else '')+tr).replace('\n','\x1f')
    rows[k]=row
conn.close()
with (assets/'dict.dat').open('wb') as f:
    words=sorted(rows)
    f.write(struct.pack('>I',(len(words)+127)//128))
    for i in range(0,len(words),128):
        block=words[i:i+128]
        key=block[0].encode()
        data=zlib.compress(('\n'.join(k+'\t'+rows[k] for k in block)).encode('utf8'),9)
        f.write(struct.pack('>H',len(key))+key+struct.pack('>I',len(data))+data)
print(len(rows),'entries', (assets/'dict.dat').stat().st_size, 'bytes')
for key in ('hello','crisp','bank','language','etra','sunrise'):print(key,rows.get(key,'-')[:70])
