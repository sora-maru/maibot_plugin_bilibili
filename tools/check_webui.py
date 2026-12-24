from __future__ import annotations

import argparse
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def build_harness(host: Path, root: Path) -> str:
    source = (host / "dashboard/src/lib/plugin-custom-page.ts").read_text(encoding="utf-8")
    policy_section = source.split("const POLICY =", 1)[1].split("const SDK", 1)[0]
    policy = "".join(re.findall(r'"([^"\n]*)"', policy_section))
    sdk = source.split("const SDK = `", 1)[1].split("`", 1)[0].replace("__MAIBOT_NONCE__", json.dumps("verification"))
    html = (root / "webui/index.html").read_text(encoding="utf-8")
    document = f'<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="{policy}"><meta name="referrer" content="no-referrer"><script>{sdk}</script></head><body>{html}</body></html>'
    declaration = json.loads((root / "webui.json").read_text(encoding="utf-8"))["pages"][0]
    prefix = "<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'></head><body style='margin:0'><iframe title='插件管理页验证' sandbox='allow-scripts allow-forms' style='width:100%;height:3200px;border:0;display:block'></iframe><script>"
    setup = "const frame=document.querySelector('iframe');const declaration=" + json.dumps(declaration, ensure_ascii=False) + ";"
    setup += "const documentSource=" + json.dumps(document, ensure_ascii=False).replace("</", r"<\/") + ";"
    bridge = r"""
window.stats={active:0,max:0,requests:[],errors:[]};let logged=false,polls=0,login='idle';
const state={streams:[{stream_id:'chat-a',name:'测试群'},{stream_id:'chat-b',name:'另一个聊天'}],subscriptions:[{stream_id:'chat-a',session_name:'测试群',uid:'42',up_name:'测试昵称',options:'lottery 广告 at_all',filter_types:['lottery'],filter_regex:['广告'],at_all:true,live_atall:false,at_users:['1'],pending:true},{stream_id:'chat-b',session_name:'另一个聊天',uid:'99',up_name:'第二作者',options:'video',filter_types:['video'],filter_regex:[],at_all:false,live_atall:false,at_users:[],pending:false}],pending:[{id:'retry-1',stream_id:'chat-a',uid:42,category:'dynamic',status:'retrying',retry_count:1,max_retries:3,time:1800000000,next_retry_at:1800000060},{id:'defer-1',stream_id:'chat-a',uid:42,category:'live',status:'deferred',retry_count:0,max_retries:3,time:1800000000,next_retry_at:1800000120},{id:'fail-1',stream_id:'chat-a',uid:42,category:'dynamic',status:'failed',retry_count:3,max_retries:3,time:1800000000,next_retry_at:0,last_error:'DeliveryUncertain'}],diagnostics:{auth_source:'qrcode',account_uid:'123456',risk_polls:2,last_success_notify_ts:1800000000,quiet_hours:{enabled:true,active:true,start:'23:00',end:'08:00',mode:'delay'},backoff_uids:[{uid:'42',up_name:'测试昵称',retry_in_secs:120,delay_secs:600}],pending_counts:{retrying:1,deferred:1,failed:1,legacy:0}},style:'template_2',running:true,logo_customized:false};
window.addEventListener('message',event=>{if(event.source!==frame.contentWindow||event.data?.type!=='maibot:ready')return;const channel=new MessageChannel();channel.port1.onmessage=async({data:request})=>{if(!request.id)return;stats.active++;stats.max=Math.max(stats.max,stats.active);stats.requests.push(request);try{await new Promise(resolve=>setTimeout(resolve,45));const binding=declaration[request.kind]?.[request.name];if(!binding)throw new Error('undeclared binding');let result={message:'操作成功'};if(request.name==='state')result={...state,logged_in:logged};if(request.name==='up')result={name:'测试昵称',uid:request.args.uid};if(request.name==='login_start'){login='pending';polls=0;result={status:login,image:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='};}if(request.name==='login_status'){if(login==='pending'&&++polls>=2){login='success';logged=true;}result={status:login,logged_in:logged};}if(request.name==='logout'){login='idle';logged=false;result={status:login,logged_in:logged,message:'已退出登录'};}if(request.name==='ack')state.pending=state.pending.filter(item=>item.id!==request.args.task_id);if(request.name==='retry'){const target=state.pending.find(item=>item.id===request.args.task_id)||state.pending[0];if(target)target.retry_count=0;}if(request.name==='clear_failed'){state.pending=state.pending.filter(item=>item.status!=='failed');state.diagnostics.pending_counts.failed=0;result={count:1,message:'已清除 1 条失败记录'};}if(request.name==='retry_all'){state.pending=[];state.diagnostics.pending_counts={retrying:0,deferred:0,failed:0,legacy:0};result={count:2,message:'已提交 2 条记录立即重试'};}if(request.name==='style')state.style=request.args.style;if(request.name==='save'){state.subscriptions[0].options=request.args.options;result={message:'订阅已更新'};}stats.active--;channel.port1.postMessage({id:request.id,result});}catch(error){stats.active--;stats.errors.push(error.message);channel.port1.postMessage({id:request.id,error:error.message});}};frame.contentWindow.postMessage({type:'maibot:connect',page:declaration,context:{theme:'light',language:'zh-CN',dashboardStyle:'default',styles:''},fonts:[]},'*',[channel.port2]);});frame.srcdoc=documentSource;
""".replace("\'", "'")
    return prefix + setup + bridge + "</script></body></html>"


def make_server(html: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def check_browser(url: str, edge: str, output: Path) -> list[dict]:
    from playwright.sync_api import sync_playwright

    results = []
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=edge, headless=True)
        for width in (1280, 390):
            context = browser.new_context(viewport={"width": width, "height": 844})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
            page.goto(url)
            frame = page.frame_locator("iframe")
            frame.locator("#records tr").nth(1).wait_for()
            diag_text = frame.locator("#diagnostics").inner_text()
            assert "扫码凭据" in diag_text and "123456" in diag_text
            assert "23:00–08:00" in diag_text and "当前生效中" in diag_text
            assert "测试昵称" in diag_text and "{" not in diag_text
            assert "免打扰暂缓" in frame.locator("#pending").inner_text()

            frame.locator("#search").fill("测试昵称")
            assert frame.locator("#records tr").count() == 1
            frame.get_by_role("button", name="测试推送", exact=True).click()
            frame.locator("#notice").filter(has_text="操作成功").wait_for()
            frame.locator("#search").fill("过滤互动抽奖")
            assert frame.locator("#records tr").count() == 1
            frame.locator("#search").fill("lottery")
            assert frame.locator("#records tr").count() == 1
            frame.locator("#search").fill("99")
            assert "第二作者" in frame.locator("#records").inner_text()
            frame.locator("#search").fill("另一个聊天")
            assert "第二作者" in frame.locator("#records").inner_text()
            frame.locator("#search").fill("")
            frame.locator("#chatfilter").select_option("chat-a")
            assert "第二作者" not in frame.locator("#records").inner_text()

            frame.get_by_role("button", name="编辑", exact=True).click()
            assert frame.locator("#uid").input_value() == "42"
            assert frame.locator(".visual-option[data-option='lottery']").is_checked()
            assert frame.locator(".visual-option[data-option='at_all']").is_checked()
            assert not frame.locator(".visual-option[data-option='video']").is_checked()
            assert frame.locator("#regex").input_value() == "广告"

            frame.locator(".visual-option[data-option='video']").check()
            frame.locator("#regex").fill("广告\n含 空格")
            frame.get_by_role("button", name="保存订阅", exact=True).click()
            frame.locator("#notice").filter(has_text="订阅已更新").wait_for()
            save_requests = [item for item in page.evaluate("stats")["requests"] if item["name"] == "save"]
            assert save_requests
            saved_options = save_requests[-1]["args"]["options"]
            assert "lottery" in saved_options and "video" in saved_options and "at_all" in saved_options
            assert '"含 空格"' in saved_options

            frame.locator("#clear").click()
            assert frame.locator("#uid").input_value() == ""
            assert frame.locator("#regex").input_value() == ""
            assert not frame.locator(".visual-option[data-option='lottery']").is_checked()

            frame.locator("#login").click()
            frame.locator("#qrcode").wait_for(state="visible")
            frame.locator("#loginstate").filter(has_text="扫码登录成功").wait_for(timeout=12000)
            assert not frame.locator("#qrcode").is_visible()
            frame.locator("#logout").click()
            frame.locator("#loginstate").filter(has_text="未进行扫码").wait_for()

            frame.get_by_role("button", name="清除全部失败记录", exact=True).click()
            frame.locator("#notice").filter(has_text="已清除 1 条失败记录").wait_for()
            assert "免打扰暂缓" in frame.locator("#pending").inner_text()
            assert "重试已耗尽" not in frame.locator("#pending").inner_text()

            frame.get_by_role("button", name="立即重试", exact=True).first.click()
            frame.locator("#pending").filter(has_text="0/3").wait_for()

            frame.get_by_role("button", name="全部立即重试", exact=True).click()
            frame.locator("#pending").filter(has_text="当前没有").wait_for()

            child = page.frames[1]
            child.evaluate("() => Promise.all([bridge('query','state'),bridge('query','login_status'),bridge('query','state'),bridge('query','login_status')])")
            child.evaluate("() => window.scrollTo(0, 0)")
            child.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            overflow = child.evaluate("() => document.documentElement.scrollWidth > innerWidth")
            content_height = child.evaluate("() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
            page.evaluate("(h) => { const f = document.querySelector('iframe'); if (f) f.style.height = (h + 40) + 'px'; }", content_height)
            child.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            stats = page.evaluate("stats")
            assert not overflow and not errors and not stats["errors"], (overflow, errors, stats["errors"])
            assert stats["max"] <= 2 and any(item["name"] == "test" for item in stats["requests"])
            page.screenshot(path=str(output / f"webui-{width}.png"), full_page=True)
            results.append({"width": width, "max_bridge": stats["max"], "overflow": overflow, "script_errors": errors, "requests": len(stats["requests"]), "passed": True})
            context.close()
        browser.close()
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="使用真实宿主网页脚本和沙箱验证插件管理页；接口响应为测试夹具")
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--edge", default=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    parser.add_argument("--output", type=Path, default=Path("dist/validation"))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    server = make_server(build_harness(args.host, Path(__file__).resolve().parents[1]), args.port)
    url = f"http://127.0.0.1:{server.server_port}"
    if args.serve:
        print(url, flush=True)
        server.serve_forever()
    else:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            print(json.dumps(check_browser(url, args.edge, args.output), ensure_ascii=False, indent=2))
        finally:
            server.shutdown()
