package app.etra;

import android.app.Application;
import android.app.Service;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.hardware.HardwareBuffer;
import android.os.*;
import java.util.List;

/** Private, bound-only process. No overlays, history or persisted input here. */
public final class InferenceService extends Service {
    private Data data;
    private Translator translator;
    private Ocr scanner;

    // Decoder checks frequently. Bound the number of cross-process checks.
    private static Translator.Cancel cancellation(ICancel caller){
        return new Translator.Cancel(){
            long next;
            public boolean stopped(){
                long now=SystemClock.uptimeMillis();
                if(now<next)return false;
                next=now+32;
                try{return caller.stopped();}catch(RemoteException gone){return true;}
            }
        };
    }
    private final IInference.Stub api=new IInference.Stub(){
        @Override public Bitmap snapshot(HardwareBuffer source,int colorSpaceId){
            // Keep GPU readback and temporary textures out of the resident service.
            try(HardwareBuffer owned=source){
                ColorSpace space=null;
                for(ColorSpace.Named name:ColorSpace.Named.values()){
                    ColorSpace c=ColorSpace.get(name);
                    if(c.getId()==colorSpaceId){space=c;break;}
                }
                Bitmap gpu=Bitmap.wrapHardwareBuffer(owned,space);
                if(gpu==null)return null;
                Bitmap cpu;
                try{cpu=gpu.copy(Bitmap.Config.ARGB_8888,false);}
                finally{gpu.recycle();}
                if(cpu==null)return null;
                int w=cpu.getWidth(),h=cpu.getHeight();
                float ratio=Math.min(1f,2400f/Math.max(w,h));
                if(ratio==1f)return cpu;
                Bitmap frame=Bitmap.createScaledBitmap(cpu,Math.max(1,Math.round(w*ratio)),
                        Math.max(1,Math.round(h*ratio)),true);
                if(frame!=cpu)cpu.recycle();
                return frame;
            }catch(RuntimeException|OutOfMemoryError error){return null;}
        }
        @Override public synchronized void prepareOcr(){
            try{
                if(scanner==null)scanner=new Ocr(data.files);
                scanner.prepare();
            }catch(Exception|LinkageError|OutOfMemoryError ignored){
                // An optional warm-up failure is retried by recognize().
            }
        }
        @Override public synchronized Bundle recognize(Bitmap region,ICancel caller){
            if(region==null)return null;
            try{
                Translator.Cancel stop=cancellation(caller);
                Translator.check(stop);
                int w=region.getWidth(),h=region.getHeight();
                int[] pixels=new int[w*h];
                region.getPixels(pixels,0,w,0,0,w,h);
                region.recycle();
                if(scanner==null)scanner=new Ocr(data.files);
                List<Ocr.Line> lines=scanner.run(pixels,w,h,stop);
                int[] rects=new int[4*lines.size()];
                String[] strings=new String[lines.size()];
                for(int i=0;i<lines.size();i++){
                    Ocr.Line b=lines.get(i);
                    rects[4*i]=b.l;rects[4*i+1]=b.t;rects[4*i+2]=b.r;rects[4*i+3]=b.b;
                    strings[i]=b.text;
                }
                Bundle result=new Bundle();
                result.putIntArray("boxes",rects);
                result.putStringArray("lines",strings);
                return result;
            }catch(Exception|LinkageError|OutOfMemoryError error){return null;}
            finally{if(!region.isRecycled())region.recycle();}
        }
        @Override public synchronized String translate(String text,ICancel caller){
            try{
                Translator.Cancel stop=cancellation(caller);
                Translator.check(stop);
                if(translator==null)translator=new Translator(data);
                return translator.translate(text,stop);
            }catch(Exception|LinkageError|OutOfMemoryError error){return null;}
        }
    };
    @Override public IBinder onBind(Intent intent){
        if(data==null)data=Engine.assets(this);
        return api;
    }
    @Override public void onDestroy(){
        super.onDestroy();
        // Unbinding alone would leave the runtime and graphics caches in a
        // cached Android process. This process hosts only this bound service.
        if(Build.VERSION.SDK_INT<28 || (getPackageName()+":inference").equals(Application.getProcessName()))
            android.os.Process.killProcess(android.os.Process.myPid());
    }
}
