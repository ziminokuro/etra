package app.etra;

import android.app.*;
import android.content.*;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.hardware.display.DisplayManager;
import android.os.*;
import android.provider.Settings;
import android.view.*;
import android.view.WindowManager.LayoutParams;
import android.widget.*;
import java.util.concurrent.CancellationException;

/** One overlay and one user-selected frame source per process. Main thread only. */
final class BallController implements FrameSource.Listener,RegionPicker.Listener {
    static final String CHANGED="app.etra.BALL_STATE";
    static BallController current;
    private static Object previewOwner;
    private boolean restoreAfterPreview;
    final boolean persistent;
    private final Service host;
    private final WindowManager wm;
    private final DisplayManager displays;
    private final PowerManager power;
    private final KeyguardManager keyguard;
    private final Runnable stopService;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private FrameSource capture;
    private View overlay;
    private LayoutParams params;
    private boolean stopped,registered,sleeping;
    private int displayState,screenOns,presents,rechecks;
    private int retryDelay;
    private final Runnable checkUnlock=this::checkUnlock;
    private int fullW,fullH,frames;
    private long frameStart,frameMs,jobStart,lastMs;
    private int completed;
    private volatile int generation;
    private final Runnable clipTimeout=()->clipFailure("无法读取剪贴板，请回到首页粘贴");
    private final Runnable pickerTimeout=this::cancel;
    private final BroadcastReceiver screen=new BroadcastReceiver(){
        @Override public void onReceive(Context c,Intent i){
            if(stopped)return;
            String action=i.getAction();
            if(Intent.ACTION_SCREEN_OFF.equals(action))sleep();
            else if(Intent.ACTION_SCREEN_ON.equals(action)){screenOns++;resumeIfReady();}
            else if(Intent.ACTION_USER_PRESENT.equals(action)){presents++;resumeIfReady();}
        }
    };
    // A second wake signal for devices that defer broadcasts to background apps.
    private final DisplayManager.DisplayListener displayEvents=new DisplayManager.DisplayListener(){
        @Override public void onDisplayAdded(int id){}
        @Override public void onDisplayRemoved(int id){}
        @Override public void onDisplayChanged(int id){
            if(stopped||id!=Display.DEFAULT_DISPLAY)return;
            Display d=displays.getDisplay(id);
            if(d==null||d.getState()==displayState)return;
            displayState=d.getState();
            if(displayState==Display.STATE_ON)resumeIfReady();
            else if(displayState==Display.STATE_OFF||!power.isInteractive())sleep();
        }
    };
    BallController(Service service,boolean persistent,Runnable stopService){
        this.host=service;
        this.persistent=persistent;
        this.stopService=stopService;
        wm=service.getSystemService(WindowManager.class);
        displays=service.getSystemService(DisplayManager.class);
        power=service.getSystemService(PowerManager.class);
        keyguard=service.getSystemService(KeyguardManager.class);
    }
    void start(FrameSource source){
        if(current!=null)current.end();
        capture=source;
        IntentFilter filter=new IntentFilter(Intent.ACTION_SCREEN_OFF);
        filter.addAction(Intent.ACTION_SCREEN_ON);
        filter.addAction(Intent.ACTION_USER_PRESENT);
        // USER_PRESENT can come from SystemUI under a separate UID. Only accept
        // these protected system broadcasts, then check the actual keyguard state.
        if(Build.VERSION.SDK_INT>=33)host.registerReceiver(screen,filter,Context.RECEIVER_EXPORTED);
        else host.registerReceiver(screen,filter);
        registered=true;
        displays.registerDisplayListener(displayEvents,ui);
        Engine.init(host);
        current=this;
        notifyActivity();
        sleeping=true;
        resumeIfReady();
    }
    private boolean unlocked(){
        return power.isInteractive()&&!keyguard.isKeyguardLocked();
    }
    void resumeIfReady(){
        if(stopped||!sleeping)return;
        ui.removeCallbacks(checkUnlock);
        retryDelay=120;
        checkUnlock();
    }
    // USER_PRESENT may precede the actual keyguard transition or be skipped.
    // Keep a single pending check only while the display is interactive and locked.
    private void checkUnlock(){
        if(stopped||!sleeping||!power.isInteractive())return;
        if(keyguard.isKeyguardLocked()){
            rechecks++;
            ui.postDelayed(checkUnlock,retryDelay);
            retryDelay=Math.min(2000,retryDelay*2);
            return;
        }
        sleeping=false;
        showBall();
    }
    private boolean usable(){
        if(stopped||sleeping)return false;
        if(!unlocked()){sleep();return false;}
        return true;
    }
    private void sleep(){
        ui.removeCallbacks(checkUnlock);
        if(sleeping)return;
        sleeping=true;
        ui.removeCallbacksAndMessages(null);
        removeOverlay();
        capture.detach();
        if(Engine.bound()||Engine.queue.getActiveCount()!=0)Engine.queue.execute(Engine::unload);
    }
    private void notifyActivity(){
        host.sendBroadcast(new Intent(CHANGED).setPackage(host.getPackageName()));
    }
    private int dp(int n){return Math.round(n*host.getResources().getDisplayMetrics().density);}
    static GradientDrawable round(int color,int radius){
        GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(radius);return d;
    }
    private void message(String text){Toast.makeText(host,text,Toast.LENGTH_SHORT).show();}

    @SuppressWarnings("deprecation")
    private void measureDisplay(){
        if(Build.VERSION.SDK_INT>=30){
            Rect bounds=wm.getMaximumWindowMetrics().getBounds();
            fullW=bounds.width();fullH=bounds.height();
        }else{
            Point p=new Point();wm.getDefaultDisplay().getRealSize(p);
            fullW=p.x;fullH=p.y;
        }
    }

    private void removeOverlay(){
        generation++;
        ui.removeCallbacks(pickerTimeout);
        ui.removeCallbacks(clipTimeout);
        if(overlay!=null){
            // A view is registered by addView even before its first traversal.
            if(overlay.getParent()!=null)wm.removeViewImmediate(overlay);
            overlay=null;
            SelectionService.sync();
        }
    }

    private void attach(View v,int w,int h,int x,int y,boolean focus){
        if(!usable())return;
        params=new LayoutParams(w,h,persistent?LayoutParams.TYPE_ACCESSIBILITY_OVERLAY:LayoutParams.TYPE_APPLICATION_OVERLAY,
                focus?0:LayoutParams.FLAG_NOT_FOCUSABLE,PixelFormat.TRANSLUCENT);
        if(v instanceof BallMenu || v instanceof ClipPrompt){
            params.flags|=LayoutParams.FLAG_NOT_TOUCH_MODAL|LayoutParams.FLAG_ALT_FOCUSABLE_IM;
            if(v instanceof BallMenu)params.flags|=LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH;
        }
        params.gravity=Gravity.TOP|Gravity.LEFT;
        params.x=x;params.y=y;
        params.windowAnimations=0;
        if(v instanceof DockBall)((DockBall)v).place(params);
        params.setTitle(v instanceof RegionPicker?"etra 框选":"etra 悬浮翻译");
        try{
            wm.addView(v,params);overlay=v;
        }catch(RuntimeException e){message("悬浮窗权限不可用");end();}
    }

    private void showBall(){
        if(stopped)return;
        removeOverlay();
        if(!usable())return;
        restoreAfterPreview=previewOwner!=null;
        if(restoreAfterPreview)return;
        if(!persistent&&!Settings.canDrawOverlays(host)){end();return;}
        measureDisplay();
        int width=fullW,height=fullH-dp(48);
        if(Build.VERSION.SDK_INT>=30){
            Insets bars=wm.getMaximumWindowMetrics().getWindowInsets().getInsetsIgnoringVisibility(
                    WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());
            width=fullW-bars.left-bars.right;
            height=fullH-bars.top-bars.bottom;
        }
        DockBall ball=new DockBall(host,width,height,this::requestFrame,this::clipboard,this::menu,
                persistent?Engine::prepareFrame:null);
        attach(ball,0,0,0,0,false);
        SelectionService.sync();
    }

    // Keep even the largest overlay away from the sliders. Do not dismiss
    // an in-progress selection, menu or translation when showing settings.
    static void preview(Object token,boolean visible){
        // A dismissed dialog can send its callback after rotation has already
        // created a new preview. Only the active owner may restore the ball.
        if(!visible&&previewOwner!=token)return;
        previewOwner=visible?token:null;
        BallController c=current;
        if(c==null)return;
        if(visible&&c.overlay instanceof DockBall){
            c.restoreAfterPreview=true;
            c.removeOverlay();
        }else if(!visible&&c.restoreAfterPreview&&!c.sleeping)c.showBall();
    }

    private View.OnTouchListener dragCard(){
        return new View.OnTouchListener(){
            float dx,dy;
            int left,top;
            boolean moved;
            @Override public boolean onTouch(View v,MotionEvent e){
                if(stopped||!(overlay instanceof FloatingCard))return false;
                switch(e.getActionMasked()){
                    case MotionEvent.ACTION_DOWN:
                        dx=e.getRawX();dy=e.getRawY();left=params.x;top=params.y;moved=false;
                        break;
                    case MotionEvent.ACTION_MOVE:
                        if(!moved&&Math.hypot(e.getRawX()-dx,e.getRawY()-dy)<
                                ViewConfiguration.get(host).getScaledTouchSlop())break;
                        moved=true;
                        params.x=Math.max(0,Math.min(fullW-overlay.getWidth(),left+Math.round(e.getRawX()-dx)));
                        params.y=Math.max(0,Math.min(fullH-overlay.getHeight()-dp(46),top+Math.round(e.getRawY()-dy)));
                        wm.updateViewLayout(overlay,params);
                        break;
                }
                return true;
            }
        };
    }

    boolean canSuggest(){
        return !stopped&&!sleeping&&overlay instanceof DockBall&&unlocked();
    }
    private void menu(){
        if(!usable())return;
        int width=Math.min(fullW-dp(24),dp(292));
        int x=params.x<fullW/2?dp(12):fullW-width-dp(12);
        int height=Math.min(fullH-dp(90),dp(292));
        int y=Math.max(dp(8),Math.min(fullH-height-dp(76),params.y-dp(90)));
        removeOverlay();
        attach(new BallMenu(host,this),width,height,x,y,true);
    }
    void selectionSettings(){
        showBall();
        try{
            host.startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        }catch(RuntimeException e){message("请在系统无障碍设置中开启 etra 智能划词");}
    }
    // Android only lets the focused app read the clipboard. Request focus on
    // a visible prompt for this gesture, then release it as soon as we read.
    private final class ClipPrompt extends TextView {
        ClipPrompt(){
            super(host);
            setText("读取剪贴板…");setTextSize(15);setTextColor(Base.INK);
            setGravity(Gravity.CENTER);setBackground(round(Color.WHITE,dp(19)));
            setElevation(dp(6));
        }
        @Override public void onWindowFocusChanged(boolean focused){
            super.onWindowFocusChanged(focused);
            if(focused)post(()->{
                if(overlay==this&&hasWindowFocus()&&usable())readClipboard();
            });
        }
    }
    void clipboard(){
        removeOverlay();
        if(!usable())return;
        attach(new ClipPrompt(),dp(166),dp(58),(fullW-dp(166))/2,fullH/3,true);
        if(overlay instanceof ClipPrompt)ui.postDelayed(clipTimeout,1800);
    }
    private void clipFailure(String reason){
        showBall();
        message(reason);
    }
    private void readClipboard(){
        CharSequence raw;
        try{
            ClipData clip=host.getSystemService(ClipboardManager.class).getPrimaryClip();
            raw=clip==null||clip.getItemCount()==0?null:clip.getItemAt(0).getText();
        }catch(RuntimeException e){clipFailure("系统限制了剪贴板访问，请回到首页粘贴");return;}
        if(raw==null||raw.length()==0){clipFailure("剪贴板没有文本，请先复制英文");return;}
        if(raw.length()>3000){clipFailure("最多翻译 3000 个字符，请分段复制");return;}
        String value=raw.toString().trim();
        if(!value.matches("(?s).*[A-Za-z].*")){clipFailure("请复制英文后再双击悬浮球");return;}
        text(value,null);
    }

    void requestFrame(){
        if(stopped)return;
        frameStart=SystemClock.elapsedRealtime();
        if(persistent&&!Engine.bound())Engine.prepareFrame();
        removeOverlay();
        int id=generation;
        // Let the compositor remove the previous ball or card before taking one frame.
        ui.postDelayed(()->{
            if(!usable()||generation!=id)return;
            measureDisplay();
            capture.request(fullW,fullH,host.getResources().getDisplayMetrics().densityDpi);
        },100);
    }
    @Override public void frame(Bitmap bitmap){
        if(!usable()){bitmap.recycle();return;}
        frames++;
        RegionPicker picker=new RegionPicker(host,bitmap,fullW,fullH,this);
        attach(picker,-1,-1,0,0,true);
        frameMs=SystemClock.elapsedRealtime()-frameStart;
        if(!stopped)ui.postDelayed(pickerTimeout,45000);
    }
    @Override public void failed(String reason){message(reason);showBall();}
    @Override public void revoked(){end();}
    @Override public void cancel(){showBall();}

    @Override public void select(int[] pixels,int w,int h,Rect selection){
        translate(null,pixels,w,h,selection);
    }
    void text(String value,Rect selection){
        translate(value,null,0,0,selection);
    }
    private void translate(String value,int[] pixels,int w,int h,Rect selection){
        jobStart=SystemClock.elapsedRealtime();
        removeOverlay();
        if(!usable())return;
        int id=generation;
        int width=Math.min(dp(370),fullW-dp(22));
        int available=fullH-dp(86);
        FloatingCard card=new FloatingCard(host,available,dragCard(),this::showBall,this::requestFrame);
        // Keep the original text visible. On a wide display use the free side.
        int x=(fullW-width)/2;
        int y=selection==null?Math.max(dp(12),(available-dp(215))/2):
                selection.centerY()<fullH/2?Math.max(dp(12),available-dp(330)):dp(12);
        if(selection!=null&&Math.max(selection.left,fullW-selection.right)>=width+dp(32)){
            x=selection.centerX()<fullW/2?fullW-width-dp(16):dp(16);
            y=Math.max(dp(12),(available-dp(215))/2);
        }
        attach(card,width,-2,x,y,false);
        if(overlay!=card)return;
        Engine.queue.execute(()->{
            try{
                Translator.Cancel stop=()->generation!=id;
                Translator.check(stop);
                String original=value!=null?value:Ocr.join(Engine.recognize(pixels,w,h,stop)).trim();
                Translator.check(stop);
                if(original.isEmpty()||!original.matches("(?s).*[A-Za-z].*")){
                    finishCard(id,card,null,"未识别到英文。请框住完整文字，受保护的页面无法取图。");
                }else if(original.length()>3000){
                    finishCard(id,card,null,"选区文字太长，请分段框选。");
                }else{
                    ui.post(()->{if(generation==id)card.recognized(original);});
                    Engine.Answer result=Engine.answer(original,stop);
                    finishCard(id,card,result,null);
                }
            }catch(CancellationException ignored){}
            catch(Exception|LinkageError|OutOfMemoryError e){
                finishCard(id,card,null,"识别或翻译未完成，请缩小框选范围后重试。");
            }finally{Engine.idle(25);}
        });
    }
    private void finishCard(int id,FloatingCard card,Engine.Answer answer,String error){
        ui.post(()->{
            if(generation!=id)return;
            card.show(answer,error);
            lastMs=SystemClock.elapsedRealtime()-jobStart;
            if(answer!=null)completed++;
        });
    }


    void rotate(){
        if(!stopped&&!sleeping){capture.detach();showBall();}
    }
    void dump(java.io.PrintWriter out){
        out.println("sleeping="+sleeping+" overlay="+(overlay==null?"none":overlay.getClass().getSimpleName())
                +(overlay instanceof DockBall?((DockBall)overlay).state():"")
                +" frames="+frames+" reading="+(capture!=null&&capture.reading())
                +" smart="+SelectionService.enabled()+" activeWorkers="+Engine.queue.getActiveCount()+" models="+Engine.loaded()
                +" interactive="+power.isInteractive()+" keyguard="+keyguard.isKeyguardLocked()
                +" screenOns="+screenOns+" presents="+presents+" rechecks="+rechecks
                +" frameMs="+frameMs+" lastMs="+lastMs+" completed="+completed+" bound="+Engine.bound());
    }
    void end(){
        if(stopped)return;
        destroy();
        stopService.run();
    }
    void destroy(){
        if(stopped)return;
        stopped=true;
        ui.removeCallbacksAndMessages(null);
        removeOverlay();
        if(registered){
            displays.unregisterDisplayListener(displayEvents);
            host.unregisterReceiver(screen);
            registered=false;
        }
        if(capture!=null){
            capture.close();capture=null;
            if(Engine.data!=null)Engine.queue.execute(Engine::unload);
        }
        if(current==this){current=null;notifyActivity();}
    }
}
