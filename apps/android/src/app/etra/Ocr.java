package app.etra;

import ai.onnxruntime.*;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

final class Ocr implements AutoCloseable {
    static final class Line {
        int l,t,r,b;
        String text;
        int h(){return b-t;}
        int mid(){return (t+b)/2;}
        Line(int l,int t,int r,int b){this.l=l;this.t=t;this.r=r;this.b=b;}
        void unite(Line other){
            l=Math.min(l,other.l);r=Math.max(r,other.r);
            t=Math.min(t,other.t);b=Math.max(b,other.b);
        }
    }
    static String join(List<Line> lines){
        StringBuilder s=new StringBuilder();
        Line previous=null;
        for(Line b:lines){
            String x=b.text.trim();
            if(previous!=null){
                char ch=s.charAt(s.length()-1);
                // Join wrapped prose, but do not feed a heading or a separate column
                // to the model as the first words of an unrelated sentence.
                int small=Math.min(previous.h(),b.h());
                boolean split=b.t-previous.b>small*.55f || Math.max(previous.h(),b.h())>small*1.28f
                        || b.mid()-previous.mid()<small*.45f || ".!?:。？！".indexOf(ch)>=0;
                if(!split && ch=='-')s.setLength(s.length()-1);
                else s.append(split?'\n':' ');
            }
            s.append(x);
            previous=b;
        }
        return s.toString();
    }

    private final Data.Files files;
    private final OrtEnvironment env=OrtEnvironment.getEnvironment();
    private OrtSession det,rec;
    private String[] chars;
    Ocr(Data.Files files){this.files=files;}
    private static final float[] mean={.485f,.456f,.406f},std={.229f,.224f,.225f};
    // PP-OCRv4 uses BGR, planar float channels. Keep the source pixels for recognition.
    private static FloatBuffer input(int[] pixels,int stride,Line crop,int w,int h,boolean detect) {
        int size=w*h;
        FloatBuffer data=ByteBuffer.allocateDirect(size*12).order(ByteOrder.nativeOrder()).asFloatBuffer();
        int[] xs=new int[w];
        for(int x=0;x<w;x++)xs[x]=crop.l+(int)((x+.5)*(crop.r-crop.l)/w);
        for(int y=0;y<h;y++){
            int row=(crop.t+(int)((y+.5)*crop.h()/h))*stride;
            for(int x=0;x<w;x++){
                int rgb=pixels[row+xs[x]];
                for(int i=0;i<3;i++){
                    float p=((rgb>>(i*8))&255)/255f;
                    data.put(i*size+y*w+x,detect?(p-mean[i])/std[i]:(p-.5f)*2);
                }
            }
        }
        return data;
    }

    void prepare() throws Exception {
        if(det==null)det=Data.session(env,files,"det");
        if(rec==null){
            chars=StandardCharsets.UTF_8.decode(files.open("chars.txt")).toString().split("\n");
            rec=Data.session(env,files,"rec");
        }
    }
    List<Line> run(int[] pixels,int w,int h, Translator.Cancel cancel) throws Exception {
        prepare();
        float scale=Math.min(1.5f,1280f/Math.max(w,h));
        int dw=Math.max(32,Math.round(w*scale/32)*32),dh=Math.max(32,Math.round(h*scale/32)*32);
        List<Line> boxes;
        try(OnnxTensor x=OnnxTensor.createTensor(env,input(pixels,w,new Line(0,0,w,h),dw,dh,true),new long[]{1,3,dh,dw});
            OrtSession.Result result=det.run(Collections.singletonMap("x",x))){
            boxes=components(((OnnxTensor)result.get(0)).getFloatBuffer(),dw,dh);
        }
        Translator.check(cancel);
        ArrayList<Line> found=new ArrayList<>();
        for(Line box:boxes){
            Translator.check(cancel);
            float dy=box.h()*.78f;
            Line roi=new Line(Math.max(0,(int)((box.l-dy)*w/dw)),Math.max(0,(int)((box.t-dy)*h/dh)),
                    Math.min(w,(int)Math.ceil((box.r+dy)*w/dw)),Math.min(h,(int)Math.ceil((box.b+dy)*h/dh)));
            if(roi.h()<5 || roi.r-roi.l<5)continue;
            roi.text=recognize(pixels,w,roi);
            if(!roi.text.isEmpty())found.add(roi);
            if(found.size()==90)break;
        }
        return found;
    }

    private String recognize(int[] pixels,int stride,Line roi) throws Exception {
        int width=Math.max(24,Math.min(1536,Math.round(48f*(roi.r-roi.l)/roi.h())));
        try(OnnxTensor x=OnnxTensor.createTensor(env,input(pixels,stride,roi,width,48,false),new long[]{1,3,48,width});
            OrtSession.Result result=rec.run(Collections.singletonMap("x",x))){
            OnnxTensor o=(OnnxTensor)result.get(0);
            FloatBuffer p=o.getFloatBuffer();
            int n=(int)o.getInfo().getShape()[2],prev=-1,count=0;
            float sum=0;
            StringBuilder text=new StringBuilder();
            for(int a=0;a<p.limit();a+=n){
                int idx=0;float best=-1;
                for(int i=0;i<n;i++){
                    float v=p.get(a+i);
                    if(v>best){best=v;idx=i;}
                }
                if(idx!=0 && idx!=prev && idx<=chars.length){text.append(chars[idx-1]);sum+=best;count++;}
                prev=idx;
            }
            if(count==0||sum/count<.48f)return "";
            return text.toString().replace('’','\'').trim();
        }
    }

    // Binary probability contours, then group nearby word contours on a common baseline.
    private static List<Line> components(FloatBuffer mask,int w,int h) {
        byte[] map=new byte[w*h];
        int[] queue=new int[map.length];
        for(int i=0;i<map.length;i++)if(mask.get(i)>.27f)map[i]=1;
        ArrayList<Line> boxes=new ArrayList<>();
        for(int i=0;i<map.length && boxes.size()<600;i++){
            if(map[i]==0)continue;
            int l=w,r=0,t=h,b=0,end=1;
            queue[0]=i;map[i]=0;
            float prob=0;
            for(int j=0;j<end;j++){
                int p=queue[j],x=p%w,y=p/w;
                prob+=mask.get(p);
                l=Math.min(l,x);r=Math.max(r,x);t=Math.min(t,y);b=Math.max(b,y);
                for(int yy=Math.max(0,y-1);yy<=Math.min(h-1,y+1);yy++)
                    for(int xx=Math.max(0,x-1);xx<=Math.min(w-1,x+1);xx++){
                        int idx=yy*w+xx;
                        if(map[idx]!=0){map[idx]=0;queue[end++]=idx;}
                    }
            }
            if(end<14 || r-l<5 || b-t<3 || prob/end<.48f || b-t>2*(r-l))continue;
            Line box=new Line(l,t,r+1,b+1);
            for(int j=boxes.size()-1;j>=0;j--) {
                Line a=boxes.get(j);
                int height=Math.max(a.h(),box.h());
                if(Math.abs(a.mid()-box.mid())<=height*.35 && Math.max(a.l,box.l)-Math.min(a.r,box.r)<height*1.35){
                    box.unite(a);boxes.remove(j);
                }
            }
            boxes.add(box);
        }
        boxes.sort(Comparator.comparingInt(Line::mid));
        return boxes;
    }

    @Override public void close() throws OrtException {
        if(det!=null)det.close();
        if(rec!=null)rec.close();
        rec=det=null;
    }
}
