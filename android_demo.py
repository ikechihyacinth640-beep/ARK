"""Generate a small, original, permission-free Android test app.

This only writes reviewed static source files into an empty owner-chosen
directory. No network, credentials, private projects, signing keys or build
commands are used. The separate CI workflow performs SDK compilation.
"""
from __future__ import annotations
import argparse
from pathlib import Path

PACKAGE = "org.ark.demo"
AGP_VERSION = "8.8.2"
GRADLE_VERSION = "8.10.2"
GRADLE_SHA256 = "31c55713e40233a8303827ceb42ca48a47267a0ad4bab9177123121e71524c26"
SDK = 35

FILES = {
    "settings.gradle": """pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories { google(); mavenCentral() }
}
rootProject.name = 'ArkDemo'
include ':app'
""",
    "build.gradle": """plugins {
    id 'com.android.application' version '8.8.2' apply false
}
""",
    "gradle.properties": """org.gradle.jvmargs=-Xmx2048m -Dfile.encoding=UTF-8
org.gradle.daemon=false
org.gradle.parallel=false
org.gradle.workers.max=2
org.gradle.caching=false
android.useAndroidX=false
""",
    "app/build.gradle": """plugins {
    id 'com.android.application'
}
android {
    namespace 'org.ark.demo'
    compileSdk 35
    buildToolsVersion '35.0.0'
    defaultConfig {
        applicationId 'org.ark.demo'
        minSdk 23
        targetSdk 35
        versionCode 1
        versionName '1.0'
    }
    compileOptions {
        sourceCompatibility JavaVersion.VERSION_17
        targetCompatibility JavaVersion.VERSION_17
    }
    lint { abortOnError true }
}
dependencies { testImplementation 'junit:junit:4.13.2' }
""",
    "app/src/main/AndroidManifest.xml": """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:allowBackup="false" android:label="@string/app_name"
        android:icon="@drawable/ic_ark" android:theme="@style/AppTheme"
        android:supportsRtl="true">
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
""",
    "app/src/main/res/values/strings.xml": """<resources>
    <string name="app_name">ARK Demo</string>
    <string name="tagline">A little progress every day</string>
    <string name="description">A simple offline focus counter. No data is uploaded, and no permissions are requested.</string>
    <string name="count_format">%1$d focus steps</string>
    <string name="increment">Complete a step</string>
    <string name="reset">Reset count</string>
</resources>
""",
    "app/src/main/res/values/styles.xml": """<resources>
    <style name="AppTheme" parent="android:style/Theme.Material.Light.NoActionBar">
        <item name="android:fontFamily">sans</item>
        <item name="android:colorAccent">#006B60</item>
        <item name="android:windowBackground">#F4F8F7</item>
        <item name="android:windowLightStatusBar">true</item>
        <item name="android:statusBarColor">#F4F8F7</item>
        <item name="android:navigationBarColor">#F4F8F7</item>
    </style>
</resources>
""",
    "app/src/main/res/drawable/ic_ark.xml": """<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="48dp" android:height="48dp" android:viewportWidth="48" android:viewportHeight="48">
    <path android:fillColor="#006B60" android:pathData="M0,0H48V48H0Z" />
    <path android:fillColor="#FFFFFF" android:pathData="M24,7L40,39H33L24,20L15,39H8Z" />
    <path android:fillColor="#B5F4E2" android:pathData="M19,29H29L32,35H16Z" />
</vector>
""",
    "app/src/main/res/layout/activity_main.xml": """<?xml version="1.0" encoding="utf-8"?>
<ScrollView xmlns:android="http://schemas.android.com/apk/res/android"
    android:id="@+id/root" android:layout_width="match_parent"
    android:layout_height="match_parent" android:fillViewport="true">
    <LinearLayout android:orientation="vertical" android:gravity="center_vertical"
        android:layout_width="match_parent" android:layout_height="wrap_content"
        android:padding="24dp">
        <TextView android:layout_width="match_parent" android:layout_height="wrap_content"
            android:text="@string/app_name" android:textSize="36sp"
            android:textStyle="bold" android:textColor="#143A36" />
        <TextView android:layout_width="match_parent" android:layout_height="wrap_content"
            android:layout_marginTop="8dp" android:text="@string/tagline"
            android:textSize="20sp" android:textColor="#274D49" />
        <TextView android:layout_width="match_parent" android:layout_height="wrap_content"
            android:layout_marginTop="16dp" android:text="@string/description"
            android:textSize="16sp" android:textColor="#274D49" />
        <TextView android:id="@+id/count" android:layout_width="match_parent"
            android:layout_height="wrap_content" android:gravity="center"
            android:layout_marginTop="32dp" android:textSize="32sp"
            android:accessibilityLiveRegion="polite" android:textStyle="bold"
            android:textColor="#006B60" />
        <Button android:id="@+id/increment" android:layout_width="match_parent"
            android:layout_height="wrap_content" android:minHeight="48dp"
            android:layout_marginTop="24dp" android:text="@string/increment" />
        <Button android:id="@+id/reset" android:layout_width="match_parent"
            android:layout_height="wrap_content" android:minHeight="48dp"
            android:text="@string/reset" />
    </LinearLayout>
</ScrollView>
""",
    "app/src/main/java/org/ark/demo/CounterState.java": """package org.ark.demo;

/** Bounded in-memory UI state; independent of Android APIs for unit tests. */
public final class CounterState {
    public static final int MAX = 9999;
    private int value;
    public CounterState(int initial) {
        value = Math.max(0, Math.min(MAX, initial));
    }
    public int get() { return value; }
    public void increment() { if (value < MAX) value++; }
    public void reset() { value = 0; }
}
""",
    "app/src/main/java/org/ark/demo/MainActivity.java": """package org.ark.demo;

import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import android.graphics.Insets;
import android.view.View;
import android.view.WindowInsets;
import android.widget.TextView;

public final class MainActivity extends Activity {
    private CounterState counter;
    private TextView countView;

    @Override public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        if (Build.VERSION.SDK_INT >= 30) {
            View root = findViewById(R.id.root);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return insets;
            });
            root.requestApplyInsets();
        }
        counter = new CounterState(savedInstanceState == null ? 0
                : savedInstanceState.getInt("count", 0));
        countView = findViewById(R.id.count);
        findViewById(R.id.increment).setOnClickListener(v -> {
            counter.increment();
            render();
        });
        findViewById(R.id.reset).setOnClickListener(v -> {
            counter.reset();
            render();
        });
        render();
    }

    private void render() {
        countView.setText(getString(R.string.count_format, counter.get()));
    }

    @Override protected void onSaveInstanceState(Bundle outState) {
        outState.putInt("count", counter.get());
        super.onSaveInstanceState(outState);
    }
}
""",
    "app/src/test/java/org/ark/demo/CounterStateTest.java": """package org.ark.demo;

import org.junit.Test;
import static org.junit.Assert.assertEquals;

public final class CounterStateTest {
    @Test public void incrementsThenResets() {
        CounterState state = new CounterState(0);
        state.increment();
        state.increment();
        assertEquals(2, state.get());
        state.reset();
        assertEquals(0, state.get());
    }
    @Test public void clampsRestoredState() {
        assertEquals(0, new CounterState(-5).get());
        assertEquals(CounterState.MAX, new CounterState(Integer.MAX_VALUE).get());
    }
    @Test public void upperBoundIsStable() {
        CounterState state = new CounterState(CounterState.MAX);
        state.increment();
        assertEquals(CounterState.MAX, state.get());
    }
}
""",
}

def generate_demo(destination: Path) -> Path:
    """Write only known files, refusing existing nonempty or symlinked paths."""
    destination = Path(destination).absolute()
    if any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ValueError("The destination and its parents must not be symlinks.")
    destination.mkdir(parents=True, exist_ok=True)
    if not destination.is_dir() or any(destination.iterdir()):
        raise ValueError("Choose an empty directory for the demo.")
    for name, content in sorted(FILES.items()):
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="\n") as out:
            out.write(content)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(generate_demo(args.destination))
