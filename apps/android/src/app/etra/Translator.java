package app.etra;

import java.util.*;
import java.nio.*;
import java.util.concurrent.CancellationException;
import ai.onnxruntime.*;

final class Translator implements AutoCloseable {
    private final Data data;
    private final OrtEnvironment env=OrtEnvironment.getEnvironment();
    private OrtSession encoder,decoder;
    private ByteBuffer embedded;
    interface Cancel {boolean stopped();}
    static void check(Cancel c){if(c.stopped())throw new CancellationException();}
    Translator(Data data){this.data=data;}

    private void load() throws Exception {
        if (decoder!=null) return;
        ByteBuffer buf=data.files.open("decoder.onnx");
        int offset=data.files.open("offset.dat").order(ByteOrder.BIG_ENDIAN).getInt();
        buf.position(offset);
        embedded=buf.slice();
        embedded.limit(65001*512);
        embedded=embedded.slice().order(ByteOrder.nativeOrder());
        if (encoder==null) encoder=Data.session(env,data.files,"encoder");
        decoder=Data.session(env,data.files,"decoder");
    }

    String translate(String text, Cancel cancel) throws Exception {
        StringBuilder result=new StringBuilder();
        for (String part:text.trim().split("(?<=[.!?])\\s+|[\\r\\n]+")) {
            check(cancel);
            part=part.trim();
            while(!part.isEmpty()) {
                check(cancel);
                int end=Math.min(part.length(),300);
                if(end<part.length()){
                    int boundary=part.lastIndexOf(' ',end);
                    if(boundary>130)end=boundary;
                }
                String chunk=part.substring(0,end);
                part=part.substring(end).trim();
                if(result.length()>0)result.append('\n');
                if(!chunk.matches(".*[a-zA-Z].*")) { result.append(chunk); continue; }
                // Mark isolated English headings as complete units for Marian.
                boolean heading=chunk.matches("[A-Z][a-z]+(?: [A-Z][a-z]+){1,6}");
                long[] ids=data.encode(heading?chunk+".":chunk);
                // Explicit Mandarin Simplified tag improves terminology. Very short
                // exclamations work better with the model's default target.
                if(!(chunk.endsWith("!") && ids.length<=9)){
                    long[] tagged=new long[ids.length+1];
                    System.arraycopy(ids,0,tagged,1,ids.length);
                    tagged[0]=5; // >>cmn_Hans<<
                    ids=tagged;
                }
                load();
                String translated=infer(ids,cancel);
                if(heading)translated=translated.replaceFirst("[。.]$","").trim();
                result.append(translated);
            }
        }
        String value=result.toString().trim();
        if(value.isEmpty())throw new IllegalStateException("没有生成译文，请换一段英文");
        return value;
    }

    private String infer(long[] ids,Cancel cancel) throws Exception {
        long[] ones=new long[ids.length];Arrays.fill(ones,1L);
        try (OnnxTensor tokens=OnnxTensor.createTensor(env,new long[][]{ids});
             OnnxTensor mask=OnnxTensor.createTensor(env,new long[][]{ones});
             OnnxTensor weights=OnnxTensor.createTensor(env,embedded.duplicate(),new long[]{65001,512},OnnxJavaType.UINT8)) {
            Map<String,OnnxTensor> in=new HashMap<>();
            in.put("input_ids",tokens); in.put("attention_mask",mask);
            in.put("embed_tokens.weight_quantized",weights);
            try (OrtSession.Result enc=encoder.run(in)) {
                return decode((OnnxTensor)enc.get(0),mask,Math.min(350,ids.length*3+12),cancel);
            }
        }
    }
private static final class Path {
        final OrtSession.Result state;
        final int token;
        final String text;
        final double score;
        Path(OrtSession.Result state,int token,String text,double score){
            this.state=state;this.token=token;this.text=text;this.score=score;
        }
    }

    // Keep two alternatives for short selections. Long passages use one pass per token.
    private String decode(OnnxTensor hidden,OnnxTensor mask,int limit,Cancel cancel) throws Exception {
        int width=limit<=96?2:1;
        OrtSession.Result first=null;
        ArrayList<OrtSession.Result> states=new ArrayList<>();
        ArrayList<Path> live=new ArrayList<>();
        live.add(new Path(null,65000,"",0));
        String best="";
        double bestScore=-Double.MAX_VALUE;
        // Each decoder invocation has one input token. Reuse a single direct
        // output across beams instead of allocating a 65k-float copy per step.
        float[] logits=new float[65001];
        FloatBuffer output=ByteBuffer.allocateDirect(logits.length*4).order(ByteOrder.nativeOrder()).asFloatBuffer();
        Set<String> caches=new LinkedHashSet<>(decoder.getOutputNames());
        caches.remove("logits");
        try(OnnxTensor scores=OnnxTensor.createTensor(env,output,new long[]{1,1,logits.length});
            OnnxTensor empty=OnnxTensor.createTensor(env,FloatBuffer.allocate(0),new long[]{1,8,0,64});
            OnnxTensor yes=OnnxTensor.createTensor(env,new boolean[]{true});
            OnnxTensor no=OnnxTensor.createTensor(env,new boolean[]{false})) {
            Map<String,OnnxTensor> pinned=Collections.singletonMap("logits",scores);
            Map<String,OnnxTensor> feed=new HashMap<>();
            feed.put("encoder_hidden_states",hidden);
            feed.put("encoder_attention_mask",mask);
            for(int step=0;step<limit && !live.isEmpty();step++){
                ArrayList<Path> candidates=new ArrayList<>();
                feed.put("use_cache_branch",step==0?no:yes);
                for(Path path:live){
                    check(cancel);
                    for(String key:decoder.getInputNames()){
                        if(!key.startsWith("past_key_values."))continue;
                        OrtSession.Result cache=key.contains(".encoder.")?first:path.state;
                        feed.put(key,cache==null?empty:(OnnxTensor)cache.get(key.replace("past_key_values.","present.")).get());
                    }
                    OrtSession.Result current;
                    try(OnnxTensor id=OnnxTensor.createTensor(env,new long[][]{{path.token}})){
                        feed.put("input_ids",id);
                        current=decoder.run(feed,caches,pinned);
                    }
                    if(first==null)first=current;
                    states.add(current);
                    output.rewind();
                    output.get(logits);
                    int top=2,second=3;
                    if(logits[3]>logits[2]){top=3;second=2;}
                    for(int i=4;i<65000;i++){
                        if(logits[i]>logits[top]){second=top;top=i;}
                        else if(logits[i]>logits[second])second=i;
                    }
                    float max=Math.max(logits[top],logits[0]);
                    double sum=0;
                    for(int i=0;i<65000;i++)if(logits[i]>max-18)sum+=Math.exp(logits[i]-max);
                    double base=path.score-max-Math.log(sum);
                    boolean ended=step>0 && (logits[0]>=logits[top] || path.text.matches("(?s).*[!！?？。]$"));
                    if(step>0 && (ended||logits[0]>=logits[second])){
                        double score=(ended?path.score:base+logits[0])/Math.pow(step+.5,.8);
                        if(score>bestScore){best=path.text;bestScore=score;}
                    }
                    if(ended)continue;
                    for(int j=0;j<width;j++){
                        int i=j==0?top:second;
                        if(j==1 && logits[i]<max-3.5f)continue;
                        String out=path.text+data.token(i);
                        if(loop(out)){
                            double score=path.score/Math.pow(step+.5,.8);
                            if(score>bestScore){best=path.text;bestScore=score;}
                            continue;
                        }
                        candidates.add(new Path(current,i,out,base+logits[i]));
                    }
                }
                candidates.sort((a,b)->Double.compare(b.score,a.score));
                live.clear();
                for(Path candidate:candidates){
                    if(live.size()>=width)break;
                    if(candidate.score/Math.pow(step+1.5,.8)>bestScore)live.add(candidate);
                }
                for(int k=states.size()-1;k>=0;k--){
                    OrtSession.Result old=states.get(k);
                    if(old==first)continue;
                    boolean used=false;
                    for(Path p:live)if(old==p.state)used=true;
                    if(!used)states.remove(k).close();
                }
            }
            if(best.isEmpty()&&!live.isEmpty())best=live.get(0).text;
            return best.replace('▁',' ').trim().replaceAll("\\s*([!?])\\s*$","$1")
                    .replaceFirst("^([^,，。!?]{1,12})(?:[,，]\\1){2,}([。!?]?)$","$1$2");
        }finally{for(OrtSession.Result r:states)r.close();}
    }
    private static boolean loop(String s){
        int n=s.length();
        for(int k=1;k<=Math.min(24,n/3);k++){
            if(s.regionMatches(n-k,s,n-2*k,k)&&s.regionMatches(n-k,s,n-3*k,k))return true;
        }
        return false;
    }
    @Override public void close() throws OrtException {
        if(decoder!=null)decoder.close();
        if(encoder!=null)encoder.close();
        decoder=encoder=null;
        embedded=null;
    }
}
