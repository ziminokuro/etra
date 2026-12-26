package app.etra;

import android.content.Context;
import android.graphics.*;
import android.os.Build;
import android.view.*;
import android.widget.*;
import java.util.Collections;

final class RegionPicker extends FrameLayout {
    interface Listener {
        void cancel();
        void select(int[] pixels,int w,int h,Rect selection);
    }
    private final Listener listener;
    private final int fullW,fullH;
    private final int[] origin=new int[2];
    private final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG|Paint.FILTER_BITMAP_FLAG);
    private final RectF area=new RectF();
    private final Rect dirty=new Rect();
    private final TextView hint;
    private final float density;
    private Bitmap snapshot;
    private float x0,y0;
    private int leftSnap;
    private boolean dragging,warming;
    RegionPicker(Context c,Bitmap snapshot,int w,int h,Listener listener){
        super(c);
        this.snapshot=snapshot;
        this.listener=listener;
        fullW=w;fullH=h;
        density=getResources().getDisplayMetrics().density;
        setWillNotDraw(false);
        setFocusableInTouchMode(true);
        setContentDescription("拖动框选英文，松手离线翻译");
        hint=new TextView(c);
        hint.setText("拖动框选英文    ·    取消  ×");
        hint.setTextSize(15);hint.setTextColor(Color.WHITE);
        hint.setPadding(dp(18),dp(12),dp(18),dp(12));
        hint.setBackground(BallController.round(0xf0122342,dp(25)));
        hint.setOnClickListener(v->listener.cancel());
        FrameLayout.LayoutParams pos=new FrameLayout.LayoutParams(-2,-2,Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL);
        pos.bottomMargin=dp(24);addView(hint,pos);
    }
    private int dp(int value){return Math.round(density*value);}
    @Override protected void onLayout(boolean changed,int l,int t,int r,int b){
        super.onLayout(changed,l,t,r,b);
        if(Build.VERSION.SDK_INT<29)return;
        // Back is decided on DOWN. Register before the first drag, within
        // Android's 200 dp per-edge budget. Keep the right edge for Back.
        WindowInsets insets=getRootWindowInsets();
        int edge=0;
        if(insets!=null){
            edge=Build.VERSION.SDK_INT>=30
                    ?insets.getInsets(WindowInsets.Type.systemGestures()).left
                    :insets.getSystemGestureInsets().left;
        }
        leftSnap=Math.min(getWidth()/4,Math.max(dp(36),edge+dp(12)));
        setSystemGestureExclusionRects(Collections.singletonList(
                new Rect(0,0,leftSnap,Math.min(getHeight(),dp(200)))));
    }
    private void updateArea(float x,float y){
        // Elsewhere the user can start just inside the Back strip and still
        // include the first letter. A reverse drag keeps its exact endpoint.
        float start=x>x0&&x0<=leftSnap?0:x0;
        area.set(start,y0,x,y);
        area.sort();
    }
    @Override protected void onDraw(Canvas canvas){
        if(snapshot==null)return;
        getLocationOnScreen(origin);
        Rect dst=new Rect(-origin[0],-origin[1],fullW-origin[0],fullH-origin[1]);
        p.setColor(Color.WHITE);
        canvas.drawBitmap(snapshot,null,dst,p);
        canvas.save();
        if(dragging)canvas.clipOutRect(area);
        canvas.drawColor(0x74081831);
        canvas.restore();
        if(!dragging)return;
        p.setStyle(Paint.Style.STROKE);
        p.setColor(0xff518cff);p.setStrokeWidth(dp(2));
        canvas.drawRoundRect(area,dp(3),dp(3),p);
        p.setStyle(Paint.Style.FILL);p.setColor(Color.WHITE);
        for(float x:new float[]{area.left,area.right})
            for(float y:new float[]{area.top,area.bottom})canvas.drawCircle(x,y,dp(3),p);
    }
    @Override public boolean dispatchKeyEvent(KeyEvent e){
        if(e.getKeyCode()!=KeyEvent.KEYCODE_BACK)return super.dispatchKeyEvent(e);
        if(e.getAction()==KeyEvent.ACTION_UP)listener.cancel();
        return true;
    }
    @Override public boolean onTouchEvent(MotionEvent e){
        if(snapshot==null)return false;
        float x=Math.max(0,Math.min(getWidth(),e.getX()));
        float y=Math.max(0,Math.min(getHeight(),e.getY()));
        switch(e.getActionMasked()){
            case MotionEvent.ACTION_DOWN:
                x0=x;y0=y;dragging=true;hint.setVisibility(INVISIBLE);area.set(x,y,x,y);break;
            case MotionEvent.ACTION_MOVE:
                if(!warming&&Math.abs(x-x0)>=dp(8)){
                    warming=true;
                    Engine.prepareOcr();
                }
                // Redraw only the old/new selection and handles on the static
                // screenshot. The other pixels of this software window stay put.
                area.roundOut(dirty);
                updateArea(x,y);
                dirty.union((int)area.left,(int)area.top,
                        (int)Math.ceil(area.right),(int)Math.ceil(area.bottom));
                dirty.inset(-dp(5),-dp(5));
                invalidate(dirty);
                return true;
            case MotionEvent.ACTION_CANCEL:
            case MotionEvent.ACTION_POINTER_DOWN:
                listener.cancel();return true;
            case MotionEvent.ACTION_UP:
                updateArea(x,y);
                if(Math.abs(x-x0)<dp(8)||area.height()<dp(6)){listener.cancel();return true;}
                float scaleX=(float)snapshot.getWidth()/fullW,scaleY=(float)snapshot.getHeight()/fullH;
                getLocationOnScreen(origin);
                Rect r=new Rect((int)((area.left+origin[0])*scaleX),(int)((area.top+origin[1])*scaleY),
                        (int)Math.ceil((area.right+origin[0])*scaleX),(int)Math.ceil((area.bottom+origin[1])*scaleY));
                if(!r.intersect(0,0,snapshot.getWidth(),snapshot.getHeight())){listener.cancel();return true;}
                int[] pixels;
                try{
                    pixels=new int[r.width()*r.height()];
                    snapshot.getPixels(pixels,0,r.width(),r.left,r.top,r.width(),r.height());
                }catch(OutOfMemoryError error){
                    Toast.makeText(getContext(),"内存不足，请缩小选区",Toast.LENGTH_SHORT).show();
                    listener.cancel();return true;
                }
                Rect selected=new Rect();
                area.roundOut(selected);
                selected.offset(origin[0],origin[1]);
                listener.select(pixels,r.width(),r.height(),selected);
                return true;
        }
        invalidate();return true;
    }
    @Override protected void onDetachedFromWindow(){
        super.onDetachedFromWindow();
        // The worker receives an independent int[] via getPixels above.
        if(snapshot!=null)snapshot.recycle();
        snapshot=null;
    }
}
