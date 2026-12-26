package app.etra;

import android.content.*;
import android.content.res.AssetFileDescriptor;
import android.content.res.AssetManager;
import android.graphics.Bitmap;
import android.hardware.HardwareBuffer;
import android.os.*;
import java.io.FileInputStream;
import java.nio.channels.FileChannel;
import java.util.*;
import java.util.concurrent.*;

// Bind, invoke and unbind on one queue. Android delivers service callbacks on main.
final class Engine {
    static final ScheduledThreadPoolExecutor queue=new ScheduledThreadPoolExecutor(1);
    static Data data;
    private static Context app;
    private static volatile Connection worker;
    private static volatile boolean models;
    private static ScheduledFuture<?> pending;
    static boolean loaded(){return models;}
    static boolean bound(){return worker!=null;}
    static synchronized void init(Context context){
        if(data!=null)return;
        app=context.getApplicationContext();
        data=assets(app);
        queue.setRemoveOnCancelPolicy(true);
    }
    static Data assets(Context context){
        AssetManager assets=context.getAssets();
        return new Data(name->{
            try(AssetFileDescriptor fd=assets.openFd(name);
                FileInputStream stream=fd.createInputStream()){
                return stream.getChannel().map(FileChannel.MapMode.READ_ONLY,fd.getStartOffset(),fd.getLength());
            }
        });
    }
    private static final class Connection implements ServiceConnection {
        final CountDownLatch ready=new CountDownLatch(1);
        volatile IInference api;
        @Override public void onServiceConnected(ComponentName name,IBinder binder){
            api=IInference.Stub.asInterface(binder);
            ready.countDown();
        }
        @Override public void onServiceDisconnected(ComponentName name){
            api=null;
            ready.countDown();
        }
        @Override public void onBindingDied(ComponentName name){onServiceDisconnected(name);}
        @Override public void onNullBinding(ComponentName name){onServiceDisconnected(name);}
    }
    private static void bind(){
        if(worker!=null)return;
        Connection c=new Connection();
        if(!app.bindService(new Intent(app,InferenceService.class),c,Context.BIND_AUTO_CREATE))
            throw new IllegalStateException("无法连接本地翻译服务");
        worker=c;
    }
    private static void release(){
        Connection c=worker;
        worker=null;models=false;
        if(c!=null)app.unbindService(c);
    }
    private interface Request<T> {T run(IInference api)throws RemoteException;}
    private static <T> T call(Request<T> request)throws Exception{
        for(int attempt=0;attempt<2;attempt++){
            bind();
            Connection c=worker;
            if(!c.ready.await(4,TimeUnit.SECONDS)){
                release();
                throw new TimeoutException("本地翻译服务未响应");
            }
            IInference api=c.api;
            if(api!=null)try{return request.run(api);}
            catch(DeadObjectException lost){/* The cached process was reclaimed. */}
            release();
        }
        throw new IllegalStateException("本地翻译服务已断开");
    }
    static void idle(){idle(90);}
    static void idle(int seconds){
        if(pending!=null)pending.cancel(false);
        pending=queue.schedule(Engine::unload,seconds,TimeUnit.SECONDS);
    }
    static void unload(){
        if(pending!=null)pending.cancel(false);
        pending=null;
        release();
        data=new Data(data.files);
    }
    static void prepareFrame(){
        queue.execute(()->{
            try{bind();}catch(RuntimeException ignored){}
            finally{idle(25);}
        });
    }
    static void prepareOcr(){
        queue.execute(()->{
            try{
                call(api->{api.prepareOcr();return null;});
                models=true;
            }catch(Exception ignored){}
            finally{idle(25);}
        });
    }
    static Bitmap snapshot(HardwareBuffer buffer,int space)throws Exception{
        try{return call(api->api.snapshot(buffer,space));}
        finally{idle(25);}
    }
    static final class Answer {
        final String text;
        final boolean word;
        Answer(String text,boolean word){this.text=text;this.word=word;}
    }
    private static ICancel cancellation(Translator.Cancel stop){
        return new ICancel.Stub(){
            @Override public boolean stopped(){return stop.stopped();}
        };
    }
    static Answer answer(String s,Translator.Cancel stop)throws Exception{
        Translator.check(stop);
        if(s.matches("[\\p{Punct}‘’“”]*[a-zA-Z'-]+[\\p{Punct}‘’“”]*")){
            String def=data.lookup(s.replaceAll("^[^a-zA-Z]+|[^a-zA-Z]+$",""));
            if(def!=null)return new Answer(def,true);
        }
        String result=call(api->api.translate(s,cancellation(stop)));
        Translator.check(stop);
        if(result==null)throw new IllegalStateException("离线翻译失败");
        models=true;
        return new Answer(result,false);
    }
    static List<Ocr.Line> recognize(int[] pixels,int w,int h,Translator.Cancel stop)throws Exception{
        Translator.check(stop);
        // Bitmap parceling transports large pixel buffers out of line. Never
        // send a full int[] in a Binder transaction or persist screen content.
        Bitmap crop=Bitmap.createBitmap(pixels,w,h,Bitmap.Config.ARGB_8888);
        Bundle result;
        try{result=call(api->api.recognize(crop,cancellation(stop)));}
        finally{crop.recycle();}
        Translator.check(stop);
        if(result==null)throw new IllegalStateException("离线识别失败");
        models=true;
        String[] lines=result.getStringArray("lines");
        int[] boxes=result.getIntArray("boxes");
        ArrayList<Ocr.Line> out=new ArrayList<>(lines.length);
        for(int i=0;i<lines.length;i++){
            Ocr.Line line=new Ocr.Line(boxes[4*i],boxes[4*i+1],boxes[4*i+2],boxes[4*i+3]);
            line.text=lines[i];out.add(line);
        }
        return out;
    }
}
