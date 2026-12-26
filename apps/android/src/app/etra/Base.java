package app.etra;

import android.app.*;
import android.content.*;
import android.graphics.*;
import android.graphics.drawable.*;
import android.os.*;
import android.speech.tts.TextToSpeech;
import android.speech.tts.Voice;
import android.view.*;
import android.widget.*;
import org.json.*;
import java.util.*;
import java.util.concurrent.CancellationException;

abstract class Base extends Activity {
    static final int BLUE=0xff2857ed,INK=0xff142342,SUB=0xff60718c,LIGHT=0xffeaf0ff,
        WHITE=0xffffffff,BG=0xfff4f7fd,NAVY=0xff18253b,WRAP=-2,FULL=-1;
    static final ArrayList<String[]> recent=new ArrayList<>();
    volatile int generation;
    private TextToSpeech speech;
    private boolean ready;
    TextView source,meaning,badge,copy,star,play;
    String english="",chinese="";
    @Override protected void onCreate(Bundle b){super.onCreate(b);Engine.init(this);}
    @Override protected void onDestroy(){
        generation++;
        if(speech!=null){speech.stop();speech.shutdown();}
        super.onDestroy();
    }

    int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    LinearLayout box(boolean row){
        LinearLayout b=new LinearLayout(this);
        b.setOrientation(row?LinearLayout.HORIZONTAL:LinearLayout.VERTICAL);
        b.setGravity(row?Gravity.CENTER_VERTICAL:Gravity.START);
        return b;
    }
    <T extends View> T add(LinearLayout parent,T view,int width,int height,float weight){
        parent.addView(view,new LinearLayout.LayoutParams(width,height,weight));return view;
    }
    <T extends View> T add(LinearLayout parent,T view){return add(parent,view,FULL,WRAP,0);}
    void space(LinearLayout parent,int size){
        boolean row=parent.getOrientation()==LinearLayout.HORIZONTAL;
        add(parent,new View(this),row?dp(size):1,row?1:dp(size),0);
    }
    void pad(View v,int x,int y){v.setPadding(dp(x),dp(y),dp(x),dp(y));}
    GradientDrawable bg(int color,int radius){
        GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(radius));return d;
    }
    void panel(View v){
        GradientDrawable d=bg(WHITE,24);float r=dp(24);
        d.setCornerRadii(new float[]{r,r,r,r,0,0,0,0});v.setBackground(d);pad(v,18,12);
    }
    TextView label(String value,int size,int color,boolean bold){
        TextView t=new TextView(this);
        t.setText(value);t.setTextSize(size);t.setTextColor(color);t.setIncludeFontPadding(false);
        t.setLineSpacing(dp(2),1);if(bold)t.setTypeface(Typeface.DEFAULT_BOLD);return t;
    }
    TextView button(String name,int icon,int color,int back,Runnable action){
        TextView v=label(name,15,color,true);v.setGravity(Gravity.CENTER);
        v.setBackground(new RippleDrawable(android.content.res.ColorStateList.valueOf(0x222855de),bg(back,13),bg(WHITE,13)));
        pad(v,10,8);v.setMinHeight(dp(46));v.setMinWidth(dp(46));
        if(icon!=0)symbol(v,icon,color);
        v.setOnClickListener(w->action.run());v.setFocusable(true);return v;
    }
    void symbol(TextView t,int icon,int color){
        Drawable d=getDrawable(icon).mutate();d.setTint(color);
        if(t.getText().length()==0){
            t.setCompoundDrawablesWithIntrinsicBounds(d,null,null,null);
            pad(t,13,8);
        }else{
            t.setCompoundDrawablesWithIntrinsicBounds(d,null,null,null);
            t.setCompoundDrawablePadding(dp(6));
        }
    }
    TextView icon(String desc,int id,int fg,int back,Runnable fn){
        TextView b=button("",id,fg,back,fn);b.setContentDescription(desc);return b;
    }
    LinearLayout brand(){
        LinearLayout row=box(true);
        ImageView logo=add(row,new ImageView(this),dp(34),dp(34),0);logo.setImageResource(R.drawable.etra);
        space(row,6);add(row,label("etra",25,INK,true),WRAP,WRAP,0);return row;
    }
    void toast(String msg){Toast.makeText(this,msg,Toast.LENGTH_SHORT).show();}
    void clipboard(String text){
        if(text.isEmpty())return;
        getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("etra",text));
        if(Build.VERSION.SDK_INT<33)toast("译文已复制");
    }
    void speak(){
        if(english.isEmpty())return;
        if(speech==null){
            speech=new TextToSpeech(this,status->runOnUiThread(()->{
                if(isDestroyed() || speech==null)return;
                if(status==TextToSpeech.SUCCESS){
                    Set<Voice> voices=speech.getVoices();
                    if(voices!=null)for(Voice v:voices){
                        if("en".equals(v.getLocale().getLanguage())&&!v.isNetworkConnectionRequired()
                            &&speech.setVoice(v)==TextToSpeech.SUCCESS){ready=true;break;}
                    }
                }
                if(!ready)toast("请先安装系统离线英文语音包");else speak();
            }));
        }else if(ready){
            if(speech.isSpeaking())speech.stop();
            else if(speech.speak(english,TextToSpeech.QUEUE_FLUSH,null,"etra")==TextToSpeech.ERROR)toast("系统朗读不可用");
        }else toast("系统离线朗读暂不可用");
    }
    SharedPreferences prefs(){return getSharedPreferences("saved",MODE_PRIVATE);}
    ArrayList<String[]> favorites(){
        ArrayList<String[]> rows=new ArrayList<>();
        try{
            JSONArray arr=new JSONArray(prefs().getString("stars","[]"));
            for(int i=0;i<arr.length();i++){
                JSONArray pair=arr.getJSONArray(i);
                rows.add(new String[]{pair.getString(0),pair.getString(1)});
            }
        }catch(JSONException ignored){}
        return rows;
    }
    boolean contains(List<String[]> list,String text){for(String[] a:list)if(text.equals(a[0]))return true;return false;}
    void saveStars(List<String[]> rows){
        JSONArray a=new JSONArray();
        for(String[] x:rows)a.put(new JSONArray().put(x[0]).put(x[1]));
        prefs().edit().putString("stars",a.toString()).apply();
    }
    void toggle(){
        ArrayList<String[]> rows=favorites();
        if(rows.removeIf(x->english.equals(x[0])))toast("已取消收藏");
        else{
            if(rows.size()>=500){toast("已收藏 500 条，请先移除旧收藏");return;}
            rows.add(0,new String[]{english,chinese});toast("已收藏到本机");
        }
        saveStars(rows);updateStar();
    }
    private void updateStar(){
        boolean saved=contains(favorites(),english);
        symbol(star,R.drawable.star,saved?0xffb46c00:BLUE);
        star.setBackground(bg(saved?0xffffefca:LIGHT,13));
        star.setContentDescription(saved?"取消收藏":"收藏");
    }
    void setupResult(LinearLayout root,int maxDp){
        badge=add(root,label("英语  →  简体中文",13,SUB,false));space(root,9);
        ScrollView scroll=add(root,new ScrollView(this),FULL,dp(maxDp),0);
        LinearLayout text=new LinearLayout(this);text.setOrientation(LinearLayout.VERTICAL);scroll.addView(text);
        source=add(text,label("",17,INK,true));source.setId(1003);
        source.setTextIsSelectable(true);space(text,7);
        source.setEllipsize(android.text.TextUtils.TruncateAt.END);source.setMaxLines(2);
        source.setOnClickListener(v->source.setMaxLines(source.getMaxLines()==2?Integer.MAX_VALUE:2));
        meaning=add(text,label("",20,BLUE,true));meaning.setTextIsSelectable(true);
        space(root,10);
        LinearLayout row=add(root,box(true));
        play=add(row,icon("朗读英文",R.drawable.speaker,BLUE,LIGHT,this::speak),dp(48),dp(48),0);
        space(row,9);
        star=add(row,icon("收藏",R.drawable.star,BLUE,LIGHT,this::toggle),dp(48),dp(48),0);space(row,9);
        copy=add(row,button("复制译文",R.drawable.copy,WHITE,BLUE,()->clipboard(chinese)),0,dp(48),1);
        enable(false);
    }
    void enable(boolean ok){
        for(View v:new View[]{copy,star,play}){v.setEnabled(ok);v.setAlpha(ok?1f:.42f);}
    }
    void display(String text,String out,boolean word,boolean remember){
        english=text;chinese=out;
        badge.setText(word?"英汉词典   ·   本机离线":"英语 → 简体中文   ·   本机离线");
        source.setText(text);meaning.setTextSize(word?17:20);meaning.setText(out);
        ((View)source.getParent().getParent()).scrollTo(0,0);
        enable(true);updateStar();
        if(remember && prefs().getBoolean("recent",true)){
            recent.removeIf(x->text.equals(x[0]));
            recent.add(0,new String[]{text,out});
            if(recent.size()>20)recent.remove(20);
        }
    }
    void translate(String raw){
        String text=raw.trim();
        int id=++generation;
        enable(false);source.setMaxLines(2);source.setText(text);
        ((View)source.getParent().getParent()).scrollTo(0,0);
        meaning.setTextSize(17);meaning.setText("正在离线翻译…");
        badge.setText("英语  →  简体中文");
        if(text.isEmpty()||text.length()>3000){
            meaning.setText(text.isEmpty()?"请先选择英文":"每次最多翻译 3000 个字符，请缩小范围");return;
        }
        Engine.queue.execute(()->{
            try{
                if(generation!=id)return;
                Engine.Answer value=Engine.answer(text,()->generation!=id);
                runOnUiThread(()->{if(generation==id)display(text,value.text,value.word,true);});
            }catch(CancellationException ignored){}
            catch(Exception | LinkageError | OutOfMemoryError e){
                android.util.Log.e("etra","translation",e);
                runOnUiThread(()->{if(generation==id)meaning.setText("翻译未完成，请缩短英文或释放内存后再试。");});
            }finally{Engine.idle();}
        });
    }
}
