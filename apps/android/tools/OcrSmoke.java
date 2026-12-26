package app.etra;
import java.awt.*;
import java.awt.image.BufferedImage;
import javax.imageio.ImageIO;
import java.io.File;
public class OcrSmoke {
    public static void main(String[] args)throws Exception{
        BufferedImage img=new BufferedImage(960,700,BufferedImage.TYPE_INT_RGB);
        Graphics2D g=img.createGraphics();
        g.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING,RenderingHints.VALUE_TEXT_ANTIALIAS_ON);
        g.setColor(new Color(0xF3F6FD));g.fillRect(0,0,960,700);
        g.setColor(new Color(0x244FF0));g.fillRect(0,0,960,150);
        g.setColor(Color.WHITE);g.setFont(new Font("Arial",Font.BOLD,46));g.drawString("Travel Notes",44,93);
        g.setColor(new Color(0x172A44));g.setFont(new Font("Arial",Font.PLAIN,35));
        g.drawString("The weather is good today.",50,250);
        g.drawString("Please arrive 15 minutes early.",50,330);
        g.drawString("Where is the nearest train station?",50,410);
        g.setFont(new Font("Arial",Font.PLAIN,24));g.drawString("Keep your ticket until the end of your journey.",50,540);
        g.dispose();
        ImageIO.write(img,"png",new File("dist/ocr-test.png"));
        if(args.length>0)img=ImageIO.read(new File(args[0]));
        int w=img.getWidth(),h=img.getHeight();
        try(Ocr o=new Ocr(Smoke.data.files)){
            java.util.List<Ocr.Line> lines=o.run(img.getRGB(0,0,w,h,null,0,w),w,h,()->false);
            for(Ocr.Line b:lines)System.out.println(b.l+" "+b.t+" "+b.r+" "+b.b+" "+b.text);
            if(lines.size()<4 && args.length==0)throw new AssertionError();
        }
    }
}
