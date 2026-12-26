package app.etra;

import ai.onnxruntime.*;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.util.*;
import java.util.zip.Inflater;

final class Data {
    interface Files { ByteBuffer open(String name) throws Exception; }
    final Files files;
    private ByteBuffer dict;
    private String[] keys;
    private int[] offsets;
    private static final int TOKEN_COUNT=65001, SLOT_BASE=4*(TOKEN_COUNT+1);
    private ByteBuffer vocabulary,index;
    private String[] names;
    private HashMap<String,Integer> pieces;
    private float[] scores;
    private int longest;
    Data(Files files) { this.files = files; }

    static OrtSession session(OrtEnvironment env, Files files, String name) throws Exception {
        try (OrtSession.SessionOptions opt = new OrtSession.SessionOptions()) {
            opt.setIntraOpNumThreads(Math.min(4, Runtime.getRuntime().availableProcessors()));
            opt.setInterOpNumThreads(1);
            opt.addConfigEntry("session.intra_op.allow_spinning","0");
            opt.setMemoryPatternOptimization(false);
            opt.setCPUArenaAllocator(false);
            return env.createSession(files.open(name + ".onnx"), opt);
        }
    }

    private static String read(ByteBuffer buf, int n) {
        byte[] b = new byte[n];
        buf.get(b);
        return new String(b, StandardCharsets.UTF_8);
    }

    // Development assets and older packages have no derived indices.
    private ByteBuffer optional(String name) throws Exception {
        try { return files.open(name).order(ByteOrder.BIG_ENDIAN); }
        catch(java.io.IOException missing){return null;}
    }

    String lookup(String word) throws Exception {
        word = word.trim().toLowerCase(Locale.US);
        if (!word.matches("[a-z][a-z'-]{0,32}")) return null;
        if (dict == null) {
            ByteBuffer b = files.open("dict.dat").order(ByteOrder.BIG_ENDIAN);
            ByteBuffer headers=optional("dict.idx");
            boolean indexed=headers!=null;
            if(!indexed)headers=b;
            keys = new String[headers.getInt()];
            offsets = new int[keys.length];
            for (int i=0;i<keys.length;i++) {
                keys[i]=read(headers,headers.getShort()&65535);
                if(indexed)offsets[i]=headers.getInt();
                else {
                    offsets[i]=b.position();
                    int size=b.getInt();
                    b.position(b.position()+size);
                }
            }
            dict=b;
        }
        int i=Arrays.binarySearch(keys,word);
        if(i<0)i=-i-2;
        if(i<0)return null;
        dict.position(offsets[i]);
        byte[] block=new byte[dict.getInt()];
        dict.get(block);
        Inflater z=new Inflater();
        try {
            z.setInput(block);
            byte[] raw=new byte[256*1024];
            int n=z.inflate(raw);
            if(!z.finished())throw new IllegalStateException("词典数据不完整");
            String text="\n"+new String(raw,0,n,StandardCharsets.UTF_8)+"\n";
            int start=text.indexOf("\n"+word+"\t");
            if(start<0)return null;
            start+=word.length()+2;
            return text.substring(start,text.indexOf('\n',start)).replace('\u001f','\n');
        } finally { z.end(); }
    }

    private void vocab() throws Exception {
        if (names!=null) return;
        ByteBuffer b=files.open("pieces.dat").order(ByteOrder.BIG_ENDIAN);
        String[] tokens=new String[TOKEN_COUNT];
        index=optional("pieces.idx");
        if(index!=null){
            if(index.limit()!=SLOT_BASE+65536*4)throw new IllegalStateException("分词索引不完整");
            longest=index.getInt(0);
            vocabulary=b;
            names=tokens;
            return;
        }
        pieces=new HashMap<>(50000);
        scores=new float[tokens.length];
        for(int i=0;i<tokens.length;i++) {
            int n=b.getShort()&65535;
            scores[i]=b.getFloat();
            tokens[i]=read(b,n);
            if(scores[i]>-900) {
                pieces.put(tokens[i],i);
                longest=Math.max(longest,tokens[i].length());
            }
        }
        names=tokens;
    }

    private int piece(String s,int start,int end,int hash) {
        if(index==null)return pieces.getOrDefault(s.substring(start,end),-1);
        int slot=(hash^(hash>>>16))&65535;
        for(;;slot=(slot+1)&65535){
            int entry=index.getInt(SLOT_BASE+4*slot);
            if(entry==0)return -1;
            if((entry>>>16)!=(hash>>>16))continue;
            int id=(entry&65535)-1;
            String key=token(id);
            if(key.length()==end-start && s.startsWith(key,start))return id;
        }
    }

    private float score(int id){
        if(index==null)return scores[id];
        return vocabulary.getFloat(index.getInt(4+4*id)+2);
    }

    // Unigram Viterbi over the English SentencePiece vocabulary.
    long[] encode(String input) throws Exception {
        vocab();
        String s="▁"+Normalizer.normalize(input, Normalizer.Form.NFKC).trim().replaceAll("[\\s\\p{Z}]+","▁");
        int n=s.length();
        double[] best=new double[n+1];
        Arrays.fill(best,Double.NEGATIVE_INFINITY);
        best[0]=0;
        int[] prev=new int[n+1], token=new int[n+1];
        for(int i=0;i<n;i++) {
            if(best[i]==Double.NEGATIVE_INFINITY)continue;
            int next=i+Character.charCount(s.codePointAt(i));
            int hash=0;
            for(int j=i+1;j<=Math.min(i+longest,n);j++){
                hash=31*hash+s.charAt(j-1);
                if(j<next)continue;
                int id=piece(s,i,j,hash);
                if(id<0 && j!=next)continue;
                double v=best[i]+(id<0?-35:score(id));
                if(v>best[j]){best[j]=v;prev[j]=i;token[j]=id<0?1:id;}
            }
        }
        long[] result=new long[n+1];
        int pos=n;
        for(int i=n;i>0;i=prev[i]) {
            if(token[i]!=1 || result[pos]!=1)result[--pos]=token[i];
        }
        return Arrays.copyOfRange(result,pos,n+1);
    }
    String token(int i) {
        if(names[i]==null){
            int pos=index.getInt(4+4*i);
            vocabulary.position(pos+6);
            names[i]=read(vocabulary,vocabulary.getShort(pos)&65535);
        }
        return names[i];
    }
}
