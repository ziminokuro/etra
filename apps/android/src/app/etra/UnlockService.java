package app.etra;

import android.accessibilityservice.AccessibilityService;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.hardware.HardwareBuffer;
import android.os.Handler;
import android.os.Looper;
import android.view.Display;
import android.view.accessibility.AccessibilityEvent;
import android.widget.Toast;

/** Optional API 30+ service. No event subscriptions, node access or gesture dispatch. */
public final class UnlockService extends AccessibilityService {
    private BallController controller;
    @Override protected void onServiceConnected(){
        super.onServiceConnected();
        if(controller!=null)controller.destroy();
        controller=new BallController(this,true,this::disableSelf);
        try{
            controller.start(new TapSource(controller));
        }catch(RuntimeException e){
            Toast.makeText(this,"无法启动解锁即用模式，请尝试屏幕共享模式",Toast.LENGTH_LONG).show();
            controller.end();
        }
    }
    @Override public void onAccessibilityEvent(AccessibilityEvent event){}
    @Override public void onInterrupt(){}
    @Override public void onConfigurationChanged(Configuration c){
        super.onConfigurationChanged(c);
        if(controller!=null)controller.rotate();
    }
    @Override public boolean onUnbind(Intent intent){
        if(controller!=null){controller.destroy();controller=null;}
        return super.onUnbind(intent);
    }
    @Override public void onDestroy(){
        if(controller!=null)controller.destroy();
        super.onDestroy();
    }
    @Override protected void dump(java.io.FileDescriptor fd,java.io.PrintWriter out,String[] args){
        if(controller!=null)controller.dump(out);
    }

    // A result can arrive after screen off, rotation or disconnection. Always close
    // its buffer, and only deliver a frame to the request that initiated it.
    private final class TapSource implements FrameSource {
        private final Handler main=new Handler(Looper.getMainLooper());
        private final FrameSource.Listener listener;
        private volatile int serial;
        private boolean pending;
        private final Runnable timeout=()->fail("取图超时，请重新点击悬浮球");
        TapSource(FrameSource.Listener listener){this.listener=listener;}
        public boolean reading(){return pending;}
        public void detach(){
            main.removeCallbacks(timeout);
            pending=false;
            serial++;
        }
        public void close(){detach();}
        private void fail(String reason){
            detach();
            listener.failed(reason);
        }
        public void request(int w,int h,int dpi){
            if(pending)return;
            pending=true;
            int id=++serial;
            main.postDelayed(timeout,3200);
            try{
                takeScreenshot(Display.DEFAULT_DISPLAY,getMainExecutor(),new TakeScreenshotCallback(){
                    @Override public void onFailure(int error){
                        if(serial!=id)return;
                        fail(error==ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT?
                                "取图太快，请稍后再试":"当前页面无法取图，请检查无障碍服务或换一个页面");
                    }
                    @Override public void onSuccess(ScreenshotResult result){
                        HardwareBuffer buffer=result.getHardwareBuffer();
                        if(serial!=id){buffer.close();return;}
                        int space=result.getColorSpace()==null?-1:result.getColorSpace().getId();
                        Engine.queue.execute(()->{
                            try(HardwareBuffer owned=buffer){
                                if(serial!=id)return;
                                Bitmap frame=Engine.snapshot(owned,space);
                                if(frame==null)throw new IllegalStateException();
                                main.post(()->{
                                    if(serial!=id){frame.recycle();return;}
                                    detach();
                                    listener.frame(frame);
                                });
                            }catch(Exception|LinkageError|OutOfMemoryError error){
                                main.post(()->{if(serial==id)fail("无法读取屏幕，请稍后重试");});
                            }
                        });
                    }
                });
            }catch(RuntimeException e){fail("无法截图，请检查 etra 无障碍服务");}
        }
    }
}
