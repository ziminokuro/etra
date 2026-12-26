package app.etra;

import android.content.Context;
import android.graphics.*;
import android.graphics.drawable.Drawable;
import android.view.*;
import android.widget.*;

final class BallMenu extends ScrollView {
    private final LinearLayout body;
    private final BallController owner;
    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private TextView label(String text,int size,int color,boolean bold){
        TextView t=new TextView(getContext());
        t.setText(text);t.setTextColor(color);t.setTextSize(size);
        t.setGravity(Gravity.CENTER_VERTICAL);t.setIncludeFontPadding(false);
        if(bold)t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }
    BallMenu(Context c,BallController owner){
        super(c);
        this.owner=owner;
        setBackground(BallController.round(Color.WHITE,dp(22)));
        setElevation(dp(8));setFocusableInTouchMode(true);
        body=new LinearLayout(c);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(12),dp(5),dp(12),dp(12));
        addView(body);
        header("etra  ·  快捷翻译");
        row(R.drawable.capture,"框选翻译","单击",Base.BLUE,owner::requestFrame);
        row(R.drawable.paste,"翻译剪贴板","双击",Base.INK,owner::clipboard);
        boolean active=SelectionService.enabled();
        row(R.drawable.image,"智能划词",active?"已开启":"未开启",active?0xff13755b:Base.INK,()->explain(active));
        row(R.drawable.clear,"关闭悬浮球","",0xffb93745,owner::end);
    }
    private void header(String text){
        LinearLayout line=new LinearLayout(getContext());
        line.setGravity(Gravity.CENTER_VERTICAL);
        TextView name=label(text,15,Base.SUB,true);
        name.setPadding(dp(10),0,0,0);
        line.addView(name,new LinearLayout.LayoutParams(0,-1,1));
        TextView close=label("×",25,Base.SUB,false);
        close.setGravity(Gravity.CENTER);close.setContentDescription("收起快捷菜单");
        close.setOnClickListener(v->owner.cancel());
        line.addView(close,dp(44),dp(44));body.addView(line,-1,dp(44));
    }
    private void row(int icon,String title,String detail,int color,Runnable click){
        LinearLayout row=new LinearLayout(getContext());
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(12),0,dp(12),0);
        row.setBackground(BallController.round(color==Base.BLUE?Base.LIGHT:Base.BG,dp(13)));
        TextView action=label(title,16,color,true);
        Drawable d=getContext().getDrawable(icon).mutate();
        d.setTint(color);d.setBounds(0,0,dp(21),dp(21));
        action.setCompoundDrawables(d,null,null,null);
        action.setCompoundDrawablePadding(dp(10));
        row.addView(action,new LinearLayout.LayoutParams(0,-1,1));
        row.addView(label(detail,13,Base.SUB,false),-2,-1);
        row.setOnClickListener(v->click.run());
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,dp(50));
        p.topMargin=dp(6);body.addView(row,p);
    }
    private void explain(boolean active){
        body.removeAllViews();
        header("智能划词");
        TextView t=label("需要单独启用「etra 智能划词」无障碍服务。系统会授予读取窗口内容的权限。\n\n选中英文时，服务会读取选区所在控件的文字和位置，可能包含敏感内容。仅临时保留选中文本，点「翻译」才在本机处理。不保存或上传。",14,Base.INK,false);
        t.setLineSpacing(dp(3),1);
        t.setPadding(dp(10),0,dp(10),dp(8));body.addView(t,-1,-2);
        if(active)row(R.drawable.clear,"停用智能划词","",0xffb93745,()->{
            SelectionService.disable();owner.cancel();
        });
        else row(R.drawable.arrow,"同意并去设置","",Base.BLUE,owner::selectionSettings);
    }
    @Override public boolean dispatchKeyEvent(KeyEvent e){
        if(e.getKeyCode()!=KeyEvent.KEYCODE_BACK)return super.dispatchKeyEvent(e);
        if(e.getAction()==KeyEvent.ACTION_UP)owner.cancel();
        return true;
    }
    @Override public boolean dispatchTouchEvent(MotionEvent e){
        if(e.getActionMasked()==MotionEvent.ACTION_OUTSIDE){owner.cancel();return true;}
        return super.dispatchTouchEvent(e);
    }
}
