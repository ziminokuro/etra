package app.etra;

import android.content.*;
import android.os.Bundle;
import android.view.*;
import android.widget.*;

public final class QuickActivity extends Base {
    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        setResult(RESULT_CANCELED);
        Intent intent=getIntent();
        boolean lookup=Intent.ACTION_PROCESS_TEXT.equals(intent.getAction());
        CharSequence value=intent.getCharSequenceExtra(lookup?Intent.EXTRA_PROCESS_TEXT:Intent.EXTRA_TEXT);
        if(value==null || value.toString().trim().isEmpty()){
            toast("没有收到英文，请选中文字后再试");finish();return;
        }
        FrameLayout dim=new FrameLayout(this);
        dim.setOnClickListener(v->finish());
        LinearLayout card=box(false);panel(card);card.setClickable(true);
        LinearLayout row=add(card,brand());
        space(row,12);
        add(row,label("快速翻译",14,SUB,false),0,WRAP,1);
        add(row,icon("关闭",R.drawable.clear,SUB,WHITE,this::finish),dp(46),dp(46),0);
        space(card,6);
        int h=getResources().getConfiguration().screenHeightDp;
        String text=value.toString().trim();
        String cached=getCallingActivity()!=null && getPackageName().equals(getCallingActivity().getPackageName())
                ?intent.getStringExtra("savedTranslation"):null;
        setupResult(card,Math.min(Math.max(90,h-204),text.length()>48?295:165));
        space(card,6);
        ScrollView scroll=new ScrollView(this);scroll.addView(card);
        dim.addView(scroll,new FrameLayout.LayoutParams(FULL,WRAP,Gravity.BOTTOM));
        setContentView(dim);
        if(cached!=null)display(text,cached,false,false);
        else translate(text);
    }
}
