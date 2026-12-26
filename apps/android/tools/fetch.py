from pathlib import Path
import argparse, shutil, zipfile, subprocess, sys
import hashlib, concurrent.futures, requests,time
root=Path(__file__).resolve().parents[1]
build=root/'build'
repo='https://huggingface.co/onnx-community/opus-mt-en-zh/resolve/4dc37afc6deb160f4c9048260d48019ee497658e/'
maven='https://repo.maven.apache.org/maven2/com/microsoft/onnxruntime/'
links={'source.spm':('https://huggingface.co/Helsinki-NLP/opus-mt-en-zh/resolve/main/source.spm','5775ddc9e3ff2fae91554da56468ad35ff56edaba870fea74447bc7234bfdaa8'),
'enc.onnx':(repo+'onnx/encoder_model_quantized.onnx','cb02c542d2ab3010766031f3ce04e9041ffb6bd2df15caa7c41f3aead7cfe6dc'),
'dec.onnx':(repo+'onnx/decoder_model_merged_quantized.onnx','c6fe901b5bae6235237f07ac0dfb421bf2a14aaaa02d4024bd1965be5b1d215e'),
'english.onnx':('https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.8.0/onnx/PP-OCRv4/rec/en_PP-OCRv4_rec_mobile.onnx','e8770c967605983d1570cdf5352041dfb68fa0c21664f49f47b155abd3e0e318'),
'ort.aar':(maven+'onnxruntime-android/1.22.0/onnxruntime-android-1.22.0.aar','04a4617a9c797cf49225595e45b5546081cb34c86ac817581141577d3b7dbfe2'),
'ort.jar':(maven+'onnxruntime/1.22.0/onnxruntime-1.22.0.jar','41bb3b51b6a2e489cd39f538d5a1c74e4333845ab1ccad63e752b6f19ebeee45'),
'r8.jar':('https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.7.18/r8-8.7.18.jar','58366f77067207c39a17d469de7b05701d2877212a9c55201bcb0af43e59e903'),
'vocab.json':(repo+'vocab.json','22c957348eed495ee925afc40a36da3e387c8a34a734c8486967c2dca271613e')}
def fetch(item):
 name,(url,sha)=item
 target=build/name
 if target.is_file() and (not sha or hashlib.file_digest(target.open('rb'),'sha256').hexdigest()==sha):return
 for k in range(3):
  try:
   with requests.get(url,stream=True,timeout=90) as r:
    print(name,r.status_code,flush=True);r.raise_for_status()
    tmp=target.with_suffix(target.suffix+'.partial')
    with tmp.open('wb') as f:
     for data in r.iter_content(1024*256):f.write(data)
   digest=hashlib.file_digest(tmp.open('rb'),'sha256').hexdigest()
   print(name,tmp.stat().st_size,digest,flush=True)
   if sha and digest!=sha:raise IOError('bad digest')
   tmp.replace(target);return
  except Exception as e:print(name,str(e)[:110],flush=True);time.sleep(1)
 raise RuntimeError(name)
def prepare_dictionary(backend):
 if (backend/'data'/'ecdict.db').is_file() or (build/'ecdict.db').is_file():
  return
 setup=backend/'scripts'/'download_models.py'
 if setup.is_file():
  subprocess.run([sys.executable,'-B',str(setup),'--only','ecdict'],check=True)
  return
 # A standalone source tree has no backend. Extract only the single DB entry.
 archive='ecdict-sqlite-28.zip'
 fetch((archive,('https://github.com/skywind3000/ECDICT/releases/download/1.0.28/'+archive,None)))
 partial=build/'ecdict.db.partial'
 with zipfile.ZipFile(build/archive) as z:
  name,=[n for n in z.namelist() if n.lower().endswith(('.db','.sqlite'))]
  with z.open(name) as source,partial.open('wb') as out:
   shutil.copyfileobj(source,out)
 partial.replace(build/'ecdict.db')

def main():
 parser=argparse.ArgumentParser(description='Prepare etra Android build inputs.')
 parser.add_argument('--jvm',action='store_true',help='Also fetch the desktop ONNX Runtime for JVM smoke tests.')
 args=parser.parse_args()
 build.mkdir(exist_ok=True)
 backend=root.parents[1]/'services'/'backend'
 local=backend/'models'/'opus-mt-en-zh-ct2'/'source.spm'
 if local.is_file() and hashlib.sha256(local.read_bytes()).hexdigest()==links['source.spm'][1]:
  shutil.copyfile(local,build/'source.spm')
 needed=[item for item in links.items() if args.jvm or item[0]!='ort.jar']
 with concurrent.futures.ThreadPoolExecutor(6) as pool:
  list(pool.map(fetch,needed))
 with zipfile.ZipFile(build/'ort.aar') as z:
  z.extract('classes.jar',build)
 prepare_dictionary(backend)

if __name__=='__main__':
 main()
