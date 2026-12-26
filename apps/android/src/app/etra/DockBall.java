package app.etra;

import android.content.*;
import android.graphics.Rect;
import android.os.Build;
import android.view.*;
import android.widget.*;
import java.util.Collections;

/** Keeps a single touch target through the transition from half-hidden to open. */
final class DockBall extends FrameLayout {
    private static final int IDLE_MS=5000;
    private final WindowManager wm;
    private final SharedPreferences position;
    private final ImageView icon;
    private final Runnable clipboard,prepare;
    private final int screenWidth,screenHeight;
    private BallStyle style;
    private int size,openWidth;
    private boolean left,tucked,down,moved,second,pending;
    private float rawX,rawY;
    private int startX,startY;

    DockBall(Context host,int width,int height,Runnable select,Runnable paste,Runnable menu,Runnable prepare){
        super(host);
        screenWidth=width;screenHeight=height;
        wm=host.getSystemService(WindowManager.class);
        position=host.getSharedPreferences("ball",Context.MODE_PRIVATE);
        clipboard=paste;
        this.prepare=prepare;
        icon=new ImageView(host);
        icon.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        addView(icon);
        setContentDescription("etra 悬浮球，单击框选，双击翻译剪贴板，长按菜单");
        setOnClickListener(v->select.run());
        setOnLongClickListener(v->{menu.run();return true;});
    }

    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private WindowManager.LayoutParams window(){return (WindowManager.LayoutParams)getLayoutParams();}
    private int limitY(){return Math.max(1,screenHeight-size);}
    private int edgeX(int width){return left?0:Math.max(0,screenWidth-width);}
    private void alignIcon(){
        icon.setLayoutParams(new FrameLayout.LayoutParams(size,size,
                Gravity.TOP|(left?Gravity.LEFT:Gravity.RIGHT)));
    }
    void place(WindowManager.LayoutParams p){
        style=new BallStyle(getContext());
        left=position.getBoolean("left",false);
        size=dp(style.size);
        openWidth=size+dp(5);
        BallStyle.configure(icon,style.size);
        p.height=size;
        p.y=Math.max(0,Math.min(limitY(),Math.round(limitY()*position.getFloat("top",.37f))));
        alignIcon();
        expand(p);
    }
    private void refresh(){
        if(!isAttachedToWindow()||down||pending)return;
        place(window());
        schedule();
    }
    private void expand(WindowManager.LayoutParams p){
        removeCallbacks(hide);
        icon.animate().cancel();
        tucked=false;
        icon.setTranslationX(left?dp(5):-dp(5));
        icon.setAlpha(style.opacity/100f);
        p.width=openWidth;
        p.x=edgeX(openWidth);
        if(isAttachedToWindow())wm.updateViewLayout(this,p);
    }
    private void schedule(){
        removeCallbacks(hide);
        if(style.autoHide&&!pending&&!down)postDelayed(hide,IDLE_MS);
    }
    private final Runnable hide=this::hideAtEdge;
    private void hideAtEdge(){
        if(!isAttachedToWindow()||down||pending||!style.autoHide)return;
        tucked=true;
        // Slide the icon inside its clipped parent. WindowManager can clamp
        // offscreen coordinates, especially for application overlays.
        icon.animate().translationX((left?-1:1)*size*.5f)
                .alpha(Math.max(.18f,style.opacity*.0045f)).setDuration(200)
                .withEndAction(()->{
                    if(!isAttachedToWindow()||!tucked)return;
                    // Return the unused part of the touch area to the app below.
                    WindowManager.LayoutParams p=window();
                    p.width=Math.max(dp(26),(size+1)/2);
                    p.x=edgeX(p.width);
                    wm.updateViewLayout(this,p);
                }).start();
    }
    private final Runnable single=()->{
        pending=false;
        if(isAttachedToWindow()&&!down)performClick();
    };
    private final Runnable hold=()->{
        if(isAttachedToWindow()&&down&&!moved){
            down=false;
            performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
            performLongClick();
        }
    };
    @Override public boolean onTouchEvent(MotionEvent e){
        WindowManager.LayoutParams p=window();
        switch(e.getActionMasked()){
            case MotionEvent.ACTION_DOWN:
                down=true;moved=false;
                second=pending;pending=false;
                removeCallbacks(single);
                if(prepare!=null)removeCallbacks(prepare);
                removeCallbacks(hide);
                if(tucked)expand(p);
                rawX=e.getRawX();rawY=e.getRawY();
                startX=p.x;startY=p.y;
                postDelayed(hold,ViewConfiguration.getLongPressTimeout());
                break;
            case MotionEvent.ACTION_MOVE:
                if(!down)break;
                float x=e.getRawX()-rawX,y=e.getRawY()-rawY;
                if(!moved&&Math.hypot(x,y)<ViewConfiguration.get(getContext()).getScaledTouchSlop())break;
                moved=true;removeCallbacks(hold);
                p.x=Math.max(0,Math.min(screenWidth-openWidth,startX+Math.round(x)));
                p.y=Math.max(0,Math.min(limitY(),startY+Math.round(y)));
                wm.updateViewLayout(this,p);
                break;
            case MotionEvent.ACTION_UP:
                if(!down)break;
                down=false;removeCallbacks(hold);
                if(moved){
                    boolean atLeft=p.x+openWidth/2<screenWidth/2;
                    position.edit().putBoolean("left",atLeft).putFloat("top",p.y/(float)limitY()).apply();
                    refresh();
                }else if(second)clipboard.run();
                else{
                    pending=true;
                    int window=ViewConfiguration.getDoubleTapTimeout();
                    // Overlap process startup with double-tap detection. Binding
                    // alone never captures a frame, reads text or loads a model.
                    if(prepare!=null)postDelayed(prepare,window/3);
                    postDelayed(single,window);
                }
                break;
            case MotionEvent.ACTION_POINTER_DOWN:
            case MotionEvent.ACTION_CANCEL:
                if(!down)break;
                down=false;removeCallbacks(hold);
                refresh();
                break;
        }
        return true;
    }
    @Override protected void onSizeChanged(int w,int h,int oldW,int oldH){
        super.onSizeChanged(w,h,oldW,oldH);
        if(Build.VERSION.SDK_INT>=29)setSystemGestureExclusionRects(
                Collections.singletonList(new Rect(0,0,w,h)));
    }
    @Override protected void onAttachedToWindow(){
        super.onAttachedToWindow();
        schedule();
    }
    @Override protected void onDetachedFromWindow(){
        if(prepare!=null)removeCallbacks(prepare);
        removeCallbacks(single);removeCallbacks(hold);removeCallbacks(hide);
        tucked=false;
        icon.animate().cancel();
        super.onDetachedFromWindow();
    }
    String state(){
        return " sizeDp="+style.size+" opacity="+style.opacity+" autoHide="+style.autoHide+
                " tucked="+tucked+" left="+left+" width="+getWidth()+" height="+getHeight()+
                " alpha="+icon.getAlpha();
    }
}
