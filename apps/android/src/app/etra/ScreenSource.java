package app.etra;

import android.graphics.*;
import android.hardware.display.*;
import android.media.*;
import android.media.projection.MediaProjection;
import android.os.Handler;
import java.nio.ByteBuffer;

/** A projection owns at most one virtual display. No reader or surface while idle. */
final class ScreenSource implements FrameSource {
    private final MediaProjection projection;
    private final Handler ui;
    private final Listener listener;
    private VirtualDisplay display;
    private ImageReader reader;
    private boolean closed;
    private int width,height,dpi;
    private final MediaProjection.Callback callback=new MediaProjection.Callback(){
        @Override public void onStop(){ if(!closed)listener.revoked(); }
    };
    private final Runnable timeout=()->fail("取图超时，请重试或重新开启悬浮球");

    ScreenSource(MediaProjection projection, Handler main, Listener listener){
        this.projection=projection;
        this.listener=listener;
        ui=main;
        projection.registerCallback(callback,main);
    }

    // Main looper serializes acquire, detach, resize and stop. The reader only
    // exists between a deliberate tap and the first frame (or the timeout).
    public void request(int w,int h,int density){
        if(closed||reader!=null)return;
        try{
            float ratio=Math.min(1f,2400f/Math.max(w,h));
            int rw=Math.max(1,Math.round(w*ratio)),rh=Math.max(1,Math.round(h*ratio));
            int scaledDpi=Math.round(density*ratio);
            reader=ImageReader.newInstance(rw,rh,PixelFormat.RGBA_8888,2);
            reader.setOnImageAvailableListener(this::receive,ui);
            if(display==null){
                display=projection.createVirtualDisplay("etra-region",rw,rh,scaledDpi,
                        DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,reader.getSurface(),null,ui);
                if(display==null)throw new IllegalStateException();
            }else{
                if(width!=rw||height!=rh||dpi!=scaledDpi)display.resize(rw,rh,scaledDpi);
                display.setSurface(reader.getSurface());
            }
            width=rw;height=rh;dpi=scaledDpi;
            ui.postDelayed(timeout,3200);
        }catch(SecurityException|IllegalStateException e){
            listener.revoked();
        }catch(RuntimeException|OutOfMemoryError e){fail("当前无法取图，请重新开启悬浮球");}
    }

    private void receive(ImageReader current){
        if(reader!=current||closed)return;
        Bitmap snapshot;
        try(Image image=current.acquireLatestImage()){
            if(image==null)return;
            Image.Plane p=image.getPlanes()[0];
            if(p.getPixelStride()!=4)throw new IllegalStateException();
            ByteBuffer src=p.getBuffer();
            snapshot=Bitmap.createBitmap(width,height,Bitmap.Config.ARGB_8888);
            if(p.getRowStride()==width*4)snapshot.copyPixelsFromBuffer(src);
            else {
                // Some GPUs align rows to a multiple of 64 pixels. Ignore padding,
                // including the last row where the padding may not be accessible.
                ByteBuffer dst=ByteBuffer.allocate(width*height*4);
                for(int y=0;y<height;y++){
                    int start=y*p.getRowStride();
                    src.limit(start+width*4);
                    src.position(start);
                    dst.put(src);
                }
                dst.rewind();
                snapshot.copyPixelsFromBuffer(dst);
            }
        }catch(RuntimeException|OutOfMemoryError error){
            fail("无法读取画面，请尝试普通应用页面");return;
        }
        detach();
        listener.frame(snapshot);
    }

    private void fail(String message){
        detach();
        if(!closed)listener.failed(message);
    }
    public void detach(){
        ui.removeCallbacks(timeout);
        if(reader==null)return;
        if(display!=null)try{display.setSurface(null);}catch(RuntimeException ignored){}
        reader.setOnImageAvailableListener(null,null);
        reader.close();
        reader=null;
    }
    public boolean reading(){return reader!=null;}
    @Override public void close(){
        closed=true;
        detach();
        if(display!=null)display.release();
        projection.unregisterCallback(callback);
        projection.stop();
    }
}
