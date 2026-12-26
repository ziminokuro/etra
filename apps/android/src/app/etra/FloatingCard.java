package app.etra;

import android.content.*;
import android.graphics.*;
import android.view.*;
import android.widget.*;

final class FloatingCard extends LinearLayout {
    private final TextView title,source,translation,copy;
    private final ProgressBar spinner;
    private final ScrollView body;
    private final int limit;
    private String result;
    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private TextView text(String s,int size,int color){
        TextView t=new TextView(getContext());
        t.setText(s);t.setTextColor(color);t.setTextSize(size);
        t.setIncludeFontPadding(false);t.setLineSpacing(dp(2),1);
        return t;
    }
    private TextView button(String s,boolean primary,Runnable onClick){
        TextView b=text(s,15,primary?Color.WHITE:Base.BLUE);
        b.setGravity(Gravity.CENTER);b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackground(BallController.round(primary?Base.BLUE:Base.LIGHT,dp(13)));
        b.setOnClickListener(v->onClick.run());return b;
    }

    FloatingCard(Context c,int maxHeight,OnTouchListener drag,Runnable dismiss,Runnable retry){
        super(c);
        setOrientation(VERTICAL);setPadding(dp(16),dp(6),dp(16),dp(14));
        setElevation(dp(7));
        setBackground(BallController.round(Color.WHITE,dp(22)));
        LinearLayout header=new LinearLayout(c);
        header.setGravity(Gravity.CENTER_VERTICAL);
        ImageView logo=new ImageView(c);logo.setImageResource(R.drawable.etra);
        header.addView(logo,dp(27),dp(27));
        title=text("etra  ·  离线识别中",15,Base.SUB);
        title.setPadding(dp(7),0,0,0);
        header.addView(title,new LayoutParams(0,-2,1));
        spinner=new ProgressBar(c);header.addView(spinner,dp(18),dp(18));
        TextView close=text("×",26,Base.SUB);close.setContentDescription("关闭翻译浮窗");
        close.setGravity(Gravity.CENTER);close.setOnClickListener(v->dismiss.run());
        header.addView(close,dp(44),dp(44));
        header.setOnTouchListener(drag);
        addView(header,-1,dp(46));
        limit=Math.max(dp(52),Math.min(dp(245),maxHeight-dp(150)));
        body=new ScrollView(c){
            @Override protected void onMeasure(int w,int h){
                super.onMeasure(w,MeasureSpec.makeMeasureSpec(limit,MeasureSpec.AT_MOST));
            }
        };
        LinearLayout stack=new LinearLayout(c);
        stack.setOrientation(VERTICAL);
        source=text("",15,Base.INK);
        source.setPadding(0,dp(6),0,dp(6));
        stack.addView(source);
        translation=text("",19,Base.BLUE);
        translation.setPadding(0,0,0,dp(13));
        stack.addView(translation);body.addView(stack);addView(body,-1,-2);
        body.setVisibility(GONE);
        LinearLayout buttons=new LinearLayout(c);
        TextView again=button("重新框选",false,retry);
        buttons.addView(again,new LayoutParams(0,dp(44),1));
        buttons.addView(new View(c),dp(9),1);
        copy=button("复制译文",true,()->{
            if(result==null)return;
            c.getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("etra",result));
            copyLabel();
        });
        buttons.addView(copy,new LayoutParams(0,dp(44),1.3f));
        copy.setEnabled(false);copy.setAlpha(.45f);
        addView(buttons,-1,-2);
    }
    private void copyLabel(){copy.setText("已复制");}
    void recognized(String text){
        source.setText(text);source.setMaxLines(2);
        source.setEllipsize(android.text.TextUtils.TruncateAt.END);
        source.setOnClickListener(v->source.setMaxLines(source.getMaxLines()==2?Integer.MAX_VALUE:2));
        title.setText("etra  ·  正在离线翻译");
        body.setVisibility(VISIBLE);
    }
    void show(Engine.Answer answer,String error){
        spinner.setVisibility(GONE);body.setVisibility(VISIBLE);
        if(answer!=null){
            result=answer.text;
            title.setText(answer.word?"etra  ·  离线词典":"etra  ·  英语 → 简体中文");
            translation.setTextSize(answer.word?16:19);
            translation.setText(result);
            copy.setEnabled(true);copy.setAlpha(1f);
        }else{
            title.setText("etra  ·  屏幕翻译");
            translation.setTextSize(16);
            translation.setText(error);
            copy.setVisibility(GONE);
        }
    }
}
