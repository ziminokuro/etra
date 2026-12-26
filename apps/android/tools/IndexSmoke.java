package app.etra;

import java.io.FileNotFoundException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.zip.*;

/** Desktop parity test. Pass the path to a packaged APK as the only argument. */
public final class IndexSmoke {
    private static void compare(Data old,Data indexed,String text) throws Exception {
        if(!Arrays.equals(old.encode(text),indexed.encode(text)))throw new AssertionError(text);
    }
    private static void lookup(Data old,Data indexed,String word) throws Exception {
        if(!Objects.equals(old.lookup(word),indexed.lookup(word)))throw new AssertionError(word);
    }
    public static void main(String[] args) throws Exception {
        Map<String,byte[]> files=new HashMap<>();
        try(ZipFile apk=new ZipFile(args[0])){
            for(String name:new String[]{"pieces.dat","pieces.idx","dict.dat","dict.idx"}){
                ZipEntry entry=apk.getEntry("assets/"+name);
                if(entry==null || entry.getMethod()!=ZipEntry.STORED)throw new AssertionError(name);
                files.put(name,apk.getInputStream(entry).readAllBytes());
            }
        }
        Data old=new Data(name->{
            if(name.endsWith(".idx"))throw new FileNotFoundException(name);
            return ByteBuffer.wrap(files.get(name));
        });
        Data indexed=new Data(name->ByteBuffer.wrap(files.get(name)));
        for(String text:new String[]{"","The weather is good today.","Where is the nearest train station?",
                "Please arrive 15 minutes early.","ß　中文🎈𠂉  ‑    💜","𝑇ℋe \n İstanbul ＡＵＥ ﬀ ①",
                "\uD800\uD800\uD800","Ö\u0300\t🎲"})compare(old,indexed,text);
        for(int i=0;i<65001;i++){
            String token=old.token(i);
            if(!token.equals(indexed.token(i)))throw new AssertionError(i);
            compare(old,indexed,token);
        }
        Random random=new Random(42);
        for(int i=0;i<2000;i++){
            StringBuilder text=new StringBuilder();
            for(int j=0;j<16;j++)text.append(old.token(random.nextInt(65001)));
            compare(old,indexed,text.toString());
        }
        ByteBuffer blocks=ByteBuffer.wrap(files.get("dict.dat"));
        int count=blocks.getInt();
        for(int i=0;i<count;i++){
            byte[] key=new byte[blocks.getShort()&65535];
            blocks.get(key);
            int size=blocks.getInt();
            blocks.position(blocks.position()+size);
            lookup(old,indexed,new String(key,StandardCharsets.UTF_8));
        }
        for(String word:new String[]{"weather","apple","English","HELLO","can't","well-being","unknownwordzzzz","xxx","中文"})
            lookup(old,indexed,word);
        System.out.println("Index parity OK. 65001 decodes, 67009 encodes, "+(count+9)+" dictionary checks.");
    }
}
