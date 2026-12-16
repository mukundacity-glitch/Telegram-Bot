"""Capture the original Remotion composition, paused on its settled frame.
Local files only: no Remotion studio server, adapters, audio or external page.
"""
from pathlib import Path
import unicodedata
import os
import subprocess
from playwright.sync_api import sync_playwright

def capture(project,chip,seconds,source_data,out):
    project=Path(project).resolve()
    exe=project/"node_modules"/".bin"/"esbuild"
    if not exe.is_file():
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=project,check=True,timeout=600)
    component,src,selector=(("WildcardMasterplan","Masterplan","[data-masterplan-root]") if chip=="wildcard" else ("FreeHitSquad","Squad","[data-squad-root]"))
    frame=round(seconds*24)
    draft=project/"pitch-still.tsx"
    draft.write_text(f"""import React from 'react';
import {{createRoot}} from 'react-dom/client';
import {{Player}} from '@remotion/player';
import {{{component}}} from './src/{src}';
window.remotion_staticBase=new URL('./public',window.location.href).pathname;
createRoot(document.getElementById('root')!).render(<Player component={{{component}}} inputProps={{{{mute:true}}}} durationInFrames={{{round(source_data['duration']*24)}}} compositionWidth={{3840}} compositionHeight={{2160}} fps={{24}} initialFrame={{{frame}}} controls={{false}} autoPlay={{false}} initiallyMuted={{true}} clickToPlay={{false}} style={{{{width:3840,height:2160}}}}/>);
""")
    subprocess.run([str(exe),draft.name,"--bundle","--platform=browser","--format=iife","--define:process.env.NODE_ENV=\"production\"","--outfile=pitch-still.js"],cwd=project,check=True,timeout=180)
    page_path=project/"pitch-still.html"
    page_path.write_text('<!doctype html><html><head><meta charset="utf-8"><style>*{box-sizing:border-box}html,body,#root{margin:0;width:3840px;height:2160px;overflow:hidden}</style></head><body><div id="root"></div><script src="./pitch-still.js"></script></body></html>')
    with sync_playwright() as pw:
        opts={}
        if os.environ.get("VORTEX_CHROMIUM_EXECUTABLE"):opts["executable_path"]=os.environ["VORTEX_CHROMIUM_EXECUTABLE"]
        browser=pw.chromium.launch(**opts,args=["--no-sandbox","--disable-dev-shm-usage"])
        try:
            page=browser.new_page(viewport={"width":3840,"height":2160},device_scale_factor=1)
            errors=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(page_path.as_uri(),wait_until="load",timeout=60000)
            try:page.wait_for_selector(selector,timeout=30000)
            except Exception as exc:raise RuntimeError(f"Original pitch failed to mount: {errors}") from exc
            page.evaluate("async()=>{await document.fonts.ready;await Promise.all([...document.images].map(im=>im.decode()));await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));}")
            if errors:raise RuntimeError("Original pitch browser errors: "+str(errors))
            checks=page.evaluate("""() => ({height:innerHeight,width:innerWidth,images:document.images.length,
                missing:[...document.images].filter(im=>!im.complete||im.naturalWidth===0).length,
                text:document.body.innerText})""")
            expected_ids=(set(source_data["opening_ids"]+source_data["bench_ids"]) if chip=="wildcard" else {p["id"] for p in source_data["players"]})
            names=[p["name"] for p in source_data["players"] if p["id"] in expected_ids]
            norm=lambda text: unicodedata.normalize("NFKC",text).casefold()
            missing_names=[n for n in names if norm(n) not in norm(checks["text"])]
            if (len(expected_ids)!=15 or len(names)!=15 or missing_names or checks["missing"] or checks["images"]<15
                    or checks["width"]!=3840 or checks["height"]!=2160):
                raise RuntimeError("Incomplete original pitch composition or missing player labels: "+str(missing_names))
            page.screenshot(path=str(out),type="png",animations="allow",timeout=60000)
        finally:browser.close()
