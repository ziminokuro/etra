package app.etra;

import android.app.*;
import android.content.*;
import android.media.projection.MediaProjectionConfig;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextUtils;
import android.view.*;
import android.view.inputmethod.*;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

public final class MainActivity extends Base {
    EditText input;
    TextView last,stars,ball;
    LinearLayout items,exampleCard;
    private AlertDialog settingsDialog;
    private ScrollView settingsBody;
    private final Object previewToken=new Object();
    boolean favoritesTab;
    static final int PICTURE=2, RESULT=3,OVERLAY=4,PROJECTION=5;
    private final BroadcastReceiver ballState=new BroadcastReceiver(){
        @Override public void onReceive(Context c,Intent i){updateBall();}
    };
    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        ScrollView scroll=new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout root=box(false);pad(root,18,13);scroll.addView(root);
        LinearLayout title=add(root,brand());add(title,new View(this),0,1,1);
        add(title,icon("设置与说明",R.drawable.settings,SUB,BG,this::settings),dp(46),dp(46),0);
        space(root,16);
        LinearLayout card=add(root,box(false));pad(card,17,16);
        card.setBackground(bg(WHITE,21));card.setElevation(dp(1));
        LinearLayout langs=add(card,box(true));
        add(langs,label("英语   →   简体中文",15,INK,true),0,WRAP,1);
        add(langs,label("●  本机离线",12,0xff17795c,false),WRAP,WRAP,0);
        space(card,13);
        input=add(card,new EditText(this),FULL,dp(124),0);
        input.setId(1001);input.setBackground(null);input.setGravity(Gravity.TOP|Gravity.START);
        input.setTextColor(INK);input.setHintTextColor(0xff8897b0);
        input.setHint("输入或粘贴英文");input.setTextSize(19);
        input.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_MULTI_LINE|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        input.setImeOptions(EditorInfo.IME_ACTION_DONE|EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(3000)});
        input.setPadding(0,0,0,0);
        space(card,8);
        LinearLayout buttons=add(card,box(true));
        add(buttons,button("粘贴",R.drawable.paste,BLUE,LIGHT,this::paste),WRAP,dp(48),0);
        add(buttons,icon("清空",R.drawable.clear,SUB,WHITE,()->input.setText("")),dp(46),dp(46),0);
        add(buttons,new View(this),0,1,1);
        add(buttons,button("翻译",R.drawable.arrow,WHITE,BLUE,this::submit),dp(100),dp(48),0);
        space(root,15);
        LinearLayout quick=add(root,box(true));
        add(quick,button("截图翻译",R.drawable.capture,0xff234ba8,0xffe4edff,this::chooseImage),0,dp(60),1);
        space(quick,10);
        add(quick,button("划词示例",R.drawable.image,0xff136963,0xffdff4f0,this::example),0,dp(60),1);
        space(root,10);
        ball=add(root,button("",0,BLUE,WHITE,this::toggleBall),FULL,dp(52),0);
        updateBall();
        exampleCard=add(root,box(false));exampleCard.setVisibility(View.GONE);
        space(root,16);
        LinearLayout tabs=add(root,box(true));
        last=add(tabs,button("最近翻译",0,INK,BG,()->{favoritesTab=false;refresh();}),WRAP,WRAP,0);
        stars=add(tabs,button("我的收藏",0,SUB,BG,()->{favoritesTab=true;refresh();}),WRAP,WRAP,0);
        add(tabs,new View(this),0,1,1);
        add(tabs,button("清空",0,SUB,BG,this::clear),WRAP,WRAP,0).setTextSize(13);
        space(root,5);
        items=add(root,box(false));items.setBackground(bg(WHITE,18));
        space(root,18);
        TextView note=add(root,label("悬浮球单击框选，双击翻译剪贴板，长按打开菜单。",13,SUB,false));
        note.setGravity(Gravity.CENTER);note.setLineSpacing(dp(4),1);
        setContentView(scroll);
        if(state!=null){
            favoritesTab=state.getBoolean("fav");
            if(state.containsKey("settingsScroll")){
                settings();
                int y=state.getInt("settingsScroll");
                ScrollView content=settingsBody;
                content.post(()->content.scrollTo(0,y));
            }
        }
    }
    @Override protected void onSaveInstanceState(Bundle b){
        b.putBoolean("fav",favoritesTab);
        if(settingsDialog!=null && settingsDialog.isShowing())
            b.putInt("settingsScroll",settingsBody.getScrollY());
        super.onSaveInstanceState(b);
    }
    @Override protected void onDestroy(){
        if(settingsDialog!=null)settingsDialog.dismiss();
        super.onDestroy();
    }
    @Override protected void onStart(){
        super.onStart();
        if(settingsDialog!=null)BallController.preview(previewToken,true);
        IntentFilter changes=new IntentFilter(BallController.CHANGED);
        if(Build.VERSION.SDK_INT>=33)registerReceiver(ballState,changes,RECEIVER_NOT_EXPORTED);
        else registerReceiver(ballState,changes);
    }
    @Override protected void onStop(){
        BallController.preview(previewToken,false);
        unregisterReceiver(ballState);
        super.onStop();
    }
    @Override protected void onResume(){
        super.onResume();
        if(BallController.current!=null)BallController.current.resumeIfReady();
        refresh();updateBall();
    }
    void updateBall(){
        BallController current=BallController.current;
        boolean active=current!=null;
        ball.setText(!active?"开启悬浮球  ·  快速翻译":current.persistent?
                "关闭悬浮球  ·  停用解锁即用":"关闭悬浮球  ·  结束屏幕共享");
        ball.setTextColor(active?0xff10725c:BLUE);
        symbol(ball,R.drawable.ball,active?0xff10725c:BLUE);
    }
    private void toggleBall(){
        if(BallController.current!=null){BallController.current.end();return;}
        if(Build.VERSION.SDK_INT<30){sharedBall();return;}
        LinearLayout body=box(false);pad(body,22,12);
        ScrollView scroll=new ScrollView(this);
        scroll.addView(body);
        AlertDialog dialog=new AlertDialog.Builder(this).setTitle("选择悬浮球模式")
                .setView(scroll).setNegativeButton("取消",null).create();
        add(body,button("解锁即用",R.drawable.ball,WHITE,BLUE,()->{
            dialog.dismiss();confirmUnlock();
        }),FULL,dp(50),0);
        space(body,8);
        add(body,label("需手动开启无障碍截图服务。熄屏暂停，解锁后自动显示悬浮球，无需共享屏幕。",14,SUB,false));
        space(body,20);
        add(body,button("屏幕共享",R.drawable.capture,BLUE,LIGHT,()->{
            dialog.dismiss();sharedBall();
        }),FULL,dp(50),0);
        space(body,8);
        add(body,label("使用系统悬浮窗和屏幕共享授权。锁屏时系统可能结束共享，再次使用需重新授权。",14,SUB,false));
        dialog.show();
    }
    private void confirmUnlock(){
        new AlertDialog.Builder(this).setTitle("允许 etra 按需截图")
                .setMessage("此模式需要无障碍服务的屏幕截图权限。单击悬浮球或「重新框选」时会截取一帧完整屏幕，可能包含敏感信息。仅识别选区，全部在本机处理，不保存或上传图片。\n\n双击仅临时读取剪贴板文字。此服务不读取控件，智能划词需另行授权。长按球打开菜单，选择「关闭悬浮球」即可停用。\n\n请在系统无障碍设置中找到并开启「etra 解锁即用」。")
                .setNegativeButton("取消",null)
                .setPositiveButton("同意并去设置",(d,i)->{
                    try{startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));}
                    catch(ActivityNotFoundException e){toast("请在系统无障碍设置中开启 etra 解锁即用");}
                }).show();
    }
    private void sharedBall(){
        if(Settings.canDrawOverlays(this)){requestScreen();return;}
        new AlertDialog.Builder(this).setTitle("开启悬浮球翻译")
                .setMessage("请在系统设置中找到 etra，允许「显示在其他应用上层」，然后返回授权共享整个屏幕。\n\n单击才读取一帧，仅识别选区，不保存图片。熄屏会暂停取图，系统可能保留共享。双击翻译剪贴板，长按打开菜单。")
                .setPositiveButton("去设置",(d,i)->{
                    try{
                        startActivityForResult(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                Uri.parse("package:"+getPackageName())),OVERLAY);
                    }catch(ActivityNotFoundException e){toast("请在系统设置中允许 etra 显示悬浮窗");}
                }).setNegativeButton("取消",null).show();
    }
    private void requestScreen(){
        MediaProjectionManager manager=getSystemService(MediaProjectionManager.class);
        if(manager==null){toast("系统不支持屏幕共享");return;}
        try{
            Intent request=Build.VERSION.SDK_INT>=34?
                    manager.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay()):
                    manager.createScreenCaptureIntent();
            startActivityForResult(request,PROJECTION);
        }catch(RuntimeException e){toast("无法打开系统屏幕共享，请检查设备限制");}
    }
    void submit(){
        String s=input.getText().toString().trim();
        if(s.isEmpty()){toast("请先输入英文");return;}
        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(input.getWindowToken(),0);
        quick(s,null);
    }
    void quick(String s,String out){
        Intent i=new Intent(this,QuickActivity.class).setAction(Intent.ACTION_SEND).putExtra(Intent.EXTRA_TEXT,s);
        if(out!=null)i.putExtra("savedTranslation",out);
        startActivityForResult(i,RESULT);
    }
    void paste(){
        ClipData data=getSystemService(ClipboardManager.class).getPrimaryClip();
        CharSequence s=data!=null && data.getItemCount()>0?data.getItemAt(0).getText():null;
        if(s==null||s.toString().trim().isEmpty()){toast("剪贴板中没有文字");return;}
        if(s.length()>3000){toast("最多支持 3000 个字符，请分段粘贴");return;}
        input.setText(s.toString());input.setSelection(input.length());
    }
    void example(){
        if(exampleCard.getVisibility()==View.VISIBLE){exampleCard.setVisibility(View.GONE);return;}
        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(input.getWindowToken(),0);
        exampleCard.setVisibility(View.VISIBLE);
        if(exampleCard.getChildCount()!=0)return;
        String sample="Please arrive 15 minutes early.";
        space(exampleCard,14);
        LinearLayout v=add(exampleCard,box(false));pad(v,16,15);v.setBackground(bg(WHITE,18));
        add(v,label("长按下方英文，选中单词或句子，在系统菜单或「更多」里点「etra 翻译」。",14,SUB,false));
        space(v,16);
        TextView english=add(v,label(sample,19,INK,true));
        // Android only adds PROCESS_TEXT actions for a TextView with a view ID.
        english.setId(1002);
        english.setTextIsSelectable(true);
        space(v,14);
        LinearLayout actions=add(v,box(true));
        add(actions,button("翻译整句",0,BLUE,LIGHT,()->quick(sample,null)),0,WRAP,1);
        add(actions,button("收起",0,SUB,WHITE,()->exampleCard.setVisibility(View.GONE)),WRAP,WRAP,0);
    }
    void chooseImage(){
        Intent picker=new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("image/*");
        try{startActivityForResult(picker,PICTURE);}catch(ActivityNotFoundException e){
            toast("请在相册中选中截图，再分享给 etra");
        }
    }
    @Override protected void onActivityResult(int code,int status,Intent data){
        super.onActivityResult(code,status,data);
        if(code==OVERLAY){
            if(Settings.canDrawOverlays(this))requestScreen();
            else toast("悬浮窗权限未开启，仍可使用截图翻译");
        }
        if(code==PROJECTION){
            if(status==RESULT_OK && data!=null && Settings.canDrawOverlays(this)){
                try{
                    startForegroundService(new Intent(this,BallService.class).putExtra(BallService.GRANT,data));
                }catch(RuntimeException e){toast("无法启动悬浮球，请重试");}
            }else toast("已取消悬浮球翻译");
        }
        if(code==PICTURE && status==RESULT_OK && data!=null && data.getData()!=null){
            startActivity(new Intent(this,ScanActivity.class).setData(data.getData())
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
        }
    }
    void refresh(){
        items.removeAllViews();
        last.setTextColor(favoritesTab?SUB:BLUE);stars.setTextColor(favoritesTab?BLUE:SUB);
        ArrayList<String[]> rows=favoritesTab?favorites():recent;
        if(rows.isEmpty()){
            TextView blank=add(items,label(favoritesTab?"点译文下方的星标，收藏到本机":
                    prefs().getBoolean("recent",true)?"翻译过的内容会在这里显示":"已关闭最近翻译记录",15,SUB,false));
            blank.setGravity(Gravity.CENTER);pad(blank,14,30);
        }
        for(String[] x:rows){
            LinearLayout entry=add(items,box(false));pad(entry,16,13);
            TextView a=add(entry,label(x[0],16,INK,true));a.setMaxLines(1);a.setEllipsize(TextUtils.TruncateAt.END);
            space(entry,4);
            TextView b=add(entry,label(x[1],14,SUB,false));b.setMaxLines(2);b.setEllipsize(TextUtils.TruncateAt.END);
            entry.setOnClickListener(view->quick(x[0],x[1]));
            add(items,new View(this),FULL,1,0).setBackgroundColor(BG);
        }
    }
    void clear(){
        if((favoritesTab?favorites():recent).isEmpty())return;
        new AlertDialog.Builder(this).setMessage(favoritesTab?"清空本机全部收藏？":"清空本次的翻译记录？")
                .setPositiveButton("清空",(d,i)->{if(favoritesTab)saveStars(new ArrayList<>());else recent.clear();refresh();})
                .setNegativeButton("取消",null).show();
    }
    private SeekBar slider(LinearLayout body,String title,TextView value,int min,int max,int current){
        LinearLayout row=add(body,box(true));
        add(row,label(title,15,INK,true),0,WRAP,1);
        add(row,value,WRAP,WRAP,0);
        SeekBar bar=add(body,new SeekBar(this),FULL,dp(46),0);
        bar.setContentDescription(title);
        bar.setMin(min);bar.setMax(max);bar.setProgress(current);
        return bar;
    }
    private void appearance(LinearLayout body){
        BallStyle initial=new BallStyle(this);
        LinearLayout header=add(body,box(true));
        header.setBackground(bg(LIGHT,18));pad(header,5,6);
        FrameLayout sample=add(header,new FrameLayout(this),dp(90),dp(82),0);
        ImageView preview=new ImageView(this);
        sample.addView(preview,new FrameLayout.LayoutParams(0,0,Gravity.CENTER));
        LinearLayout actions=add(header,box(false),0,WRAP,1);
        TextView title=add(actions,label("悬浮球外观",16,INK,true));
        title.setGravity(Gravity.CENTER);
        space(body,16);
        TextView diameter=label("",15,BLUE,true),percent=label("",15,BLUE,true);
        SeekBar size=slider(body,"大小",diameter,BallStyle.MIN_SIZE,BallStyle.MAX_SIZE,initial.size);
        SeekBar opacity=slider(body,"不透明度",percent,BallStyle.MIN_OPACITY,BallStyle.MAX_OPACITY,initial.opacity);
        Switch hide=add(body,new Switch(this),FULL,WRAP,0);
        hide.setMinHeight(dp(48));hide.setText("闲置时自动半隐藏");hide.setTextSize(15);
        hide.setTextColor(INK);hide.setChecked(initial.autoHide);
        add(body,label("5 秒后贴边淡化，点露出的部分即可框选。",13,SUB,false));

        Runnable render=()->{
            int d=size.getProgress(),a=opacity.getProgress();
            diameter.setText(d+" dp");percent.setText(a+"%");
            ViewGroup.LayoutParams p=preview.getLayoutParams();
            if(p.width!=dp(d)){
                p.width=p.height=dp(d);
                preview.setLayoutParams(p);
                BallStyle.configure(preview,d);
            }
            preview.setAlpha(a/100f);
        };
        render.run();
        Runnable apply=()->{
            render.run();
            BallStyle.save(this,size.getProgress(),opacity.getProgress(),hide.isChecked());
        };
        SeekBar.OnSeekBarChangeListener change=new SeekBar.OnSeekBarChangeListener(){
            @Override public void onProgressChanged(SeekBar bar,int progress,boolean fromUser){
                if(fromUser)apply.run();
            }
            @Override public void onStartTrackingTouch(SeekBar bar){}
            @Override public void onStopTrackingTouch(SeekBar bar){}
        };
        size.setOnSeekBarChangeListener(change);opacity.setOnSeekBarChangeListener(change);
        hide.setOnCheckedChangeListener((b,on)->apply.run());
        TextView reset=add(actions,button("恢复默认",0,BLUE,LIGHT,()->{
            size.setProgress(BallStyle.DEFAULT_SIZE);
            opacity.setProgress(BallStyle.DEFAULT_OPACITY);
            if(hide.isChecked())apply.run();
            else hide.setChecked(true);
        }));
        reset.setContentDescription("恢复悬浮球默认外观");
    }
    void settings(){
        settingsBody=new ScrollView(this);
        LinearLayout body=box(false);pad(body,22,10);settingsBody.addView(body);
        appearance(body);
        space(body,18);add(body,new View(this),FULL,dp(1),0).setBackgroundColor(LIGHT);
        space(body,12);
        CheckBox keep=add(body,new CheckBox(this));keep.setText("保留最近 20 条翻译（仅在内存中）");
        keep.setChecked(prefs().getBoolean("recent",true));
        keep.setOnCheckedChangeListener((b,yes)->{
            prefs().edit().putBoolean("recent",yes).apply();
            if(!yes)recent.clear();refresh();
        });
        space(body,14);
        add(body,label("英译中 · 离线版 0.5.2\n\n翻译与识别均在本机运行。仅在粘贴、双击悬浮球或点「翻译剪贴板」时读取剪贴板。单击框选，熄屏暂停。长按球可关闭悬浮球或管理可选的智能划词服务。\n\n星标收藏保存在本机。朗读需要系统离线英文语音。",15,SUB,false));
        space(body,17);
        add(body,button("模型与开源许可",0,BLUE,LIGHT,this::licenses));
        settingsDialog=new AlertDialog.Builder(this).setTitle("设置与说明")
                .setView(settingsBody).setPositiveButton("完成",null).show();
        BallController.preview(previewToken,true);
        settingsDialog.setOnDismissListener(d->{
            if(d==settingsDialog){
                settingsDialog=null;settingsBody=null;
                BallController.preview(previewToken,false);
            }
        });
    }
    void licenses(){
        String[] names={"模型与词典来源","ECDICT","PaddleOCR","RapidOCR","ORT","ORT-notices"};
        new AlertDialog.Builder(this).setItems(names,(d,i)->{
            try(BufferedReader r=new BufferedReader(new InputStreamReader(getAssets().open((i==0?"sources":names[i])+".txt"), StandardCharsets.UTF_8))){
                StringBuilder b=new StringBuilder();
                String line;while((line=r.readLine())!=null)b.append(line).append('\n');
                new AlertDialog.Builder(this).setTitle(names[i]).setMessage(b.toString()).setPositiveButton("确定",null).show();
            }catch(IOException e){toast("说明文件不可用");}
        }).show();
    }
}
