package app.etra;

import android.accessibilityservice.*;
import android.content.*;
import android.graphics.*;
import android.os.*;
import android.text.InputType;
import android.view.*;
import android.view.accessibility.*;
import android.widget.*;
import static android.view.accessibility.AccessibilityEvent.*;

/** Opt-in, separately revocable. Never traverses other nodes or injects gestures. */
public final class SelectionService extends AccessibilityService {
    private static SelectionService instance;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final Runnable timeout=this::clear;
    private WindowManager wm;
    private TextView button;
    private String selection;
    private Rect anchor;
    private int events;
    private String ownerPackage;
    private static final int SELECT=TYPE_VIEW_TEXT_SELECTION_CHANGED;
    private static final int DISMISS=TYPE_WINDOW_STATE_CHANGED|TYPE_VIEW_CLICKED|TYPE_VIEW_SCROLLED;
    static boolean enabled(){return instance!=null;}
    static void disable(){
        if(instance==null)return;
        SelectionService s=instance;
        s.disconnect();
        s.disableSelf();
    }
    static void sync(){
        if(instance!=null)instance.clear();
    }
    private boolean ready(){
        BallController ball=BallController.current;
        return instance==this && ball!=null && ball.canSuggest();
    }
    private void subscribe(int mask){
        if(mask==events)return;
        AccessibilityServiceInfo info=getServiceInfo();
        if(info==null)return;
        info.eventTypes=mask;
        setServiceInfo(info);
        events=mask;
    }
    @Override protected void onServiceConnected(){
        super.onServiceConnected();
        wm=getSystemService(WindowManager.class);
        // We only need the source of a selection change, never a prefetched tree.
        if(Build.VERSION.SDK_INT>=33)setCacheEnabled(false);
        instance=this;
        events=-1;
        clear();
        Toast.makeText(this,BallController.current==null?
                "智能划词已开启，请回到 etra 开启悬浮球":"选中英文后，点蓝色「翻译」按钮",Toast.LENGTH_LONG).show();
    }
    @Override public void onAccessibilityEvent(AccessibilityEvent e){
        if(!ready()){clear();return;}
        int type=e.getEventType();
        String pkg=e.getPackageName()==null?"":e.getPackageName().toString();
        if(type!=SELECT){
            if(button!=null && !pkg.equals(getPackageName()) &&
                    (type!=TYPE_WINDOW_STATE_CHANGED||!pkg.equals(ownerPackage)))clear();
            return;
        }
        if(e.isPassword()||pkg.isEmpty()||pkg.equals(getPackageName())||pkg.equals("com.android.systemui")
                ||e.getFromIndex()==e.getToIndex()){clear();return;}
        AccessibilityNodeInfo node=null;
        try{
            node=e.getSource();
            if(node==null){clear();return;}
            if(!node.isVisibleToUser()||node.isPassword()||passwordInput(node.getInputType())
                    ||(Build.VERSION.SDK_INT>=34 && node.isAccessibilityDataSensitive())){
                clear();return;
            }
            CharSequence raw=node.getText();
            int a=node.getTextSelectionStart(),b=node.getTextSelectionEnd();
            if(a<0||b<0){a=e.getFromIndex();b=e.getToIndex();}
            int first=Math.min(a,b),last=Math.max(a,b);
            if(raw==null||first<0||last>raw.length()||last<=first||last-first>3000){
                clear();return;
            }
            String selected=raw.subSequence(first,last).toString().trim();
            if(!selected.matches("(?s).*[A-Za-z].*")){clear();return;}
            Rect bounds=new Rect();
            node.getBoundsInScreen(bounds);
            if(bounds.isEmpty()){clear();return;}
            if(node.getAvailableExtraData().contains(AccessibilityNodeInfo.EXTRA_DATA_TEXT_CHARACTER_LOCATION_KEY)){
                Bundle request=new Bundle();
                request.putInt(AccessibilityNodeInfo.EXTRA_DATA_TEXT_CHARACTER_LOCATION_ARG_START_INDEX,first);
                request.putInt(AccessibilityNodeInfo.EXTRA_DATA_TEXT_CHARACTER_LOCATION_ARG_LENGTH,1);
                String key=AccessibilityNodeInfo.EXTRA_DATA_TEXT_CHARACTER_LOCATION_KEY;
                if(node.refreshWithExtraData(key,request)){
                    Parcelable[] loc=node.getExtras().getParcelableArray(key);
                    if(loc!=null && loc.length>0 && loc[0] instanceof RectF)((RectF)loc[0]).roundOut(bounds);
                }
            }
            suggest(pkg,selected,bounds);
        }catch(RuntimeException ignored){clear();}
        finally{if(node!=null)node.recycle();}
    }
    private static boolean passwordInput(int input){
        int cls=input & InputType.TYPE_MASK_CLASS, variation=input & InputType.TYPE_MASK_VARIATION;
        return (cls==InputType.TYPE_CLASS_NUMBER && variation==InputType.TYPE_NUMBER_VARIATION_PASSWORD)
            || (cls==InputType.TYPE_CLASS_TEXT && (variation==InputType.TYPE_TEXT_VARIATION_PASSWORD
                ||variation==InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
                ||variation==InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD));
    }
    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private void suggest(String pkg,String text,Rect bounds){
        if(!ready())return;
        ownerPackage=pkg;selection=text;anchor=bounds;
        int w=dp(80),h=dp(44);
        WindowManager.LayoutParams p=new WindowManager.LayoutParams(w,h,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE|WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH,
                PixelFormat.TRANSLUCENT);
        p.gravity=Gravity.TOP|Gravity.LEFT;
        int maxX=getResources().getDisplayMetrics().widthPixels-w-dp(6);
        p.x=Math.max(dp(6),Math.min(maxX,bounds.centerX()-w/2));
        p.y=bounds.bottom+dp(22);
        if(p.y+h>getResources().getDisplayMetrics().heightPixels-dp(68))
            p.y=Math.max(dp(8),bounds.top-dp(125));
        if(button==null){
            button=new TextView(this);
            button.setText("翻译");button.setContentDescription("翻译选中的英文");
            button.setGravity(Gravity.CENTER);button.setTextSize(16);
            button.setTextColor(Color.WHITE);button.setTypeface(Typeface.DEFAULT_BOLD);
            button.setBackground(BallController.round(Base.BLUE,h/2));
            button.setOnTouchListener((v,e)->{
                if(e.getActionMasked()!=MotionEvent.ACTION_OUTSIDE)return false;
                clear();return true;
            });
            button.setOnClickListener(v->{
                String value=selection;Rect loc=anchor;
                clear();
                if(value!=null&&ready())BallController.current.text(value,loc);
            });
            wm.addView(button,p);
        }else wm.updateViewLayout(button,p);
        subscribe(SELECT|DISMISS);
        ui.removeCallbacks(timeout);
        ui.postDelayed(timeout,8000);
    }
    private void clear(){
        ui.removeCallbacks(timeout);
        selection=null;anchor=null;ownerPackage=null;
        if(button!=null){
            if(button.getParent()!=null)wm.removeViewImmediate(button);
            button=null;
        }
        subscribe(ready()?SELECT:0);
    }
    @Override public void onInterrupt(){clear();}
    private void disconnect(){
        if(instance==this)instance=null;
        clear();
    }
    @Override public boolean onUnbind(Intent i){disconnect();return super.onUnbind(i);}
    @Override public void onDestroy(){disconnect();super.onDestroy();}
}
