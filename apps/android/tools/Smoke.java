package app.etra;
import java.nio.channels.FileChannel;
import java.nio.file.*;
import java.util.*;

public class Smoke {
    static Data data=new Data(name->{
        try(FileChannel f=FileChannel.open(Paths.get("assets",name))){
            return f.map(FileChannel.MapMode.READ_ONLY,0,f.size());
        }
    });
    public static void main(String[] args) throws Exception {
        for(String word:new String[]{"hello","crisp","bank","English","journey","sunrise","world","apple","translation","car","water","toward"}){
            String def=data.lookup(word);
            System.out.println(word+" "+def);
            if(def==null)throw new AssertionError(word);
        }
        System.out.println(Arrays.toString(data.encode("The weather is good today.")));
        try(Translator t=new Translator(data)){
            for(String s:new String[]{"The weather is good today.","Please arrive 15 minutes early.","Keep your ticket until the end of your journey.","The first light of dawn","The trail was quiet.","I love you.","How are you?","Hello world!","This ticket is non-refundable.","Where is the nearest train station?","This is a test. The sky is blue."}){
                long start=System.nanoTime();
                String out=t.translate(s,()->false);
                System.out.println(s+" -> "+out+" "+(System.nanoTime()-start)/1000000+"ms");
                if(!out.matches("(?s).*[\u3400-\u9fff].*"))throw new AssertionError(s);
            }
        }
    }
}
