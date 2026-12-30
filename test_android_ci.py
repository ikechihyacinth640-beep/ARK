import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET
import android_demo as demo

class AndroidDemoTests(unittest.TestCase):
    def test_identical_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            a=demo.generate_demo(base/"a"); b=demo.generate_demo(base/"b")
            self.assertEqual({p.relative_to(a):p.read_bytes() for p in a.rglob("*") if p.is_file()},
                             {p.relative_to(b):p.read_bytes() for p in b.rglob("*") if p.is_file()})
            self.assertEqual(len(list(p for p in a.rglob("*") if p.is_file())),len(demo.FILES))
    def test_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); marker=p/"keep.txt"; marker.write_text("keep me")
            with self.assertRaises(ValueError): demo.generate_demo(p)
            self.assertEqual(marker.read_text(),"keep me")
    def test_refuse_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); target=p/"target"; target.mkdir()
            link=p/"link"; link.symlink_to(target,target_is_directory=True)
            with self.assertRaises(ValueError): demo.generate_demo(link/"nested")
            self.assertFalse((target/"nested").exists())
    def test_xml_and_manifest(self):
        for path,content in demo.FILES.items():
            if path.endswith(".xml"): ET.fromstring(content)
        manifest=ET.fromstring(demo.FILES["app/src/main/AndroidManifest.xml"])
        self.assertFalse(any(e.tag.startswith("uses-permission") for e in manifest))
        ns="{http://schemas.android.com/apk/res/android}"
        app=manifest.find("application")
        self.assertEqual(app.attrib[ns+"allowBackup"],"false")
        self.assertEqual(len(app.findall("activity")),1)
    def test_versions_pinned(self):
        self.assertIn(demo.AGP_VERSION,demo.FILES["build.gradle"])
        self.assertIn("compileSdk 35",demo.FILES["app/build.gradle"])
        self.assertIn("targetSdk 35",demo.FILES["app/build.gradle"])
        self.assertIn("VERSION_17",demo.FILES["app/build.gradle"])
        self.assertIn("junit:junit:4.13.2",demo.FILES["app/build.gradle"])
    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"),"JDK not installed")
    def test_pure_java_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=demo.generate_demo(Path(tmp)/"source"); output=Path(tmp)/"classes"
            output.mkdir()
            main=Path(tmp)/"CounterCheck.java"
            main.write_text("""import org.ark.demo.CounterState;
public class CounterCheck {
 public static void main(String[] args) {
   CounterState a = new CounterState(-1);
   if (a.get()!=0) throw new AssertionError();
   a.increment(); a.increment();
   if (a.get()!=2) throw new AssertionError();
   a.reset(); if (a.get()!=0) throw new AssertionError();
   CounterState b=new CounterState(Integer.MAX_VALUE);
   b.increment(); if (b.get()!=CounterState.MAX) throw new AssertionError();
 }
}""")
            subprocess.run(["javac","--release","17","-d",str(output),
                            str(root/"app/src/main/java/org/ark/demo/CounterState.java"),str(main)],
                           check=True,timeout=20)
            subprocess.run(["java","-cp",str(output),"CounterCheck"],check=True,timeout=10)

if __name__=="__main__":
    unittest.main()
