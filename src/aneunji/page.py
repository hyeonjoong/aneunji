"""The quiz as a page on this computer only. Answers stay on the server until a question has been answered."""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .questions import Quiz
from .terminal import clean, coverage, look_again

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>aneunji</title>
<style nonce="NONCE">
:root{color-scheme:light dark;--bg:#fbfaf7;--fg:#22211e;--soft:#66625a;--line:#d8d4ca;--card:#fff;--mark:#fdf0c4;--good:#1d6b43;--bad:#9b3a22;--focus:#2b5fae}
@media(prefers-color-scheme:dark){:root{--bg:#191a1c;--fg:#e9e7e2;--soft:#a8a49b;--line:#3b3c40;--card:#222326;--mark:#4a4020;--good:#7fcf9f;--bad:#f0a08a;--focus:#8ab4f8}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.5 system-ui,sans-serif}
main{max-width:44rem;margin:0 auto;padding:1.5rem 1rem 4rem}
h1{font-size:1.25rem;line-height:1.4;font-weight:600;margin:.25rem 0 1rem;overflow-wrap:anywhere}
.small{color:var(--soft);font-size:.9rem;margin:0}
code,pre,.option{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.92rem}
.call{display:block;background:var(--card);border:1px solid var(--line);border-radius:6px;padding:.7rem .8rem;margin:0 0 1rem;white-space:pre-wrap;overflow-wrap:anywhere}
.option{display:flex;gap:.8rem;width:100%;min-height:48px;text-align:left;align-items:center;margin:.5rem 0;padding:.6rem .8rem;color:inherit;
background:var(--card);border:1px solid var(--line);border-radius:6px;cursor:pointer;overflow-wrap:anywhere}
.option span:first-child{color:var(--soft)}.option span:nth-child(2){min-width:0;flex:1}
.option:disabled{cursor:default;opacity:1}.option:not(:disabled):hover{border-color:var(--focus)}
.option.right{border:2px solid var(--good)}.option.wrong{border:2px solid var(--bad)}
.tag{font-family:system-ui,sans-serif;font-size:.85rem}.right .tag{color:var(--good)}.wrong .tag{color:var(--bad)}
:focus-visible{outline:3px solid var(--focus);outline-offset:2px}h1:focus-visible{outline:none}
pre{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:.6rem 0;overflow-x:auto;line-height:1.45}
pre div{padding:0 .8rem;min-width:max-content}pre .hit{background:var(--mark)}pre i{font-style:normal;color:var(--soft);display:inline-block;min-width:3ch;margin-right:1ch;text-align:right}
.next{font:inherit;min-height:48px;padding:.5rem 1.3rem;border-radius:6px;border:1px solid var(--fg);background:var(--fg);color:var(--bg);cursor:pointer}
details{margin:1rem 0}summary{cursor:pointer;min-height:32px}li{margin:.5rem 0;overflow-wrap:anywhere}
</style></head><body><main id="main"><p>Loading</p></main>
<script nonce="NONCE">
const main=document.getElementById("main");let quiz,at=0,answered=false;
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
async function post(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});if(!r.ok)throw 0;return r.json()}
function lost(){main.replaceChildren(el("p","","The quiz is no longer running. Start aneunji again in the terminal."))}
function codeBox(lines,hit){const p=el("pre");p.tabIndex=0;p.setAttribute("aria-label","Code");for(const [n,t] of lines){const d=el("div",n===hit?"hit":"");d.append(el("i","",n),t||" ");p.append(d)}return p}
function show(){answered=false;const q=quiz[at];const [ask,...rest]=q.prompt.split("\\n");
const h=el("h1","",ask);h.tabIndex=-1;main.replaceChildren(el("p","small",`Question ${at+1} of ${quiz.length}`),h);
if(rest.length)main.append(el("code","call",rest.join("\\n")));
q.options.forEach((t,i)=>{const b=el("button","option");b.append(el("span","",i+1),el("span","",t),el("span","tag",""));b.onclick=()=>pick(i);main.append(b)});
const d=el("details");d.append(el("summary","","Show the code"),codeBox(q.code,null));main.append(d);
const s=el("div");s.id="after";s.setAttribute("aria-live","polite");main.append(s,el("p","small",`Keys: 1 to ${q.options.length} to answer, Enter for the next question.`));h.focus()}
async function pick(i){if(answered)return;answered=true;let a;try{a=await post("answer",{question:at,choice:i})}catch{return lost()}
const all=[...main.querySelectorAll(".option")];all.forEach(b=>b.disabled=true);
all[a.answer].classList.add("right");all[a.answer].lastChild.textContent="right answer";
if(i!==a.answer){all[i].classList.add("wrong");all[i].lastChild.textContent="your answer"}
main.querySelector("details").remove();const s=document.getElementById("after");s.append(el("p","",a.why));
if(a.note)s.append(el("p","","You chose "+quiz[at].options[i]+". "+a.note));
s.append(el("p","small",a.place),codeBox(a.code,a.line));
const n=el("button","next",at+1<quiz.length?"Next question":"Finish");n.onclick=next;s.append(n);n.focus({preventScroll:true})}
async function next(){at++;if(at<quiz.length){show();scrollTo(0,0);return}let r;try{r=await post("done",{})}catch{return lost()}
const h=el("h1","",r.again.length?"Look at these again before you merge":"Nothing from this quiz to look at again");h.tabIndex=-1;main.replaceChildren(h);
if(r.again.length){const u=el("ul");r.again.forEach(t=>u.append(el("li","",t)));main.append(u)}
r.coverage.forEach(t=>main.append(el("p","small",t)));main.append(el("p","","You can close this page."));h.focus()}
addEventListener("keydown",e=>{if(e.ctrlKey||e.metaKey||e.altKey||answered||!quiz||at>=quiz.length)return;const i=Number(e.key)-1;if(e.key.trim()&&i>=0&&i<quiz[at].options.length)pick(i)});
fetch("quiz").then(r=>r.json()).then(q=>{quiz=q;show()}).catch(lost);
</script></body></html>
"""


def serve(quiz: Quiz, announce) -> list[int | None]:
    """Serve until the person presses Finish. announce(address) is called once the page is ready."""
    given: list[int | None] = [None] * len(quiz.questions)
    secret = secrets.token_urlsafe(16)
    finished = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def allowed(self) -> str | None:
            """The part after the private address, or None. The Host check stops other sites from reaching in by name."""
            home = f"127.0.0.1:{self.server.server_port}"
            origin = self.headers.get("Origin")
            if self.headers.get("Host") != home or origin not in (None, f"http://{home}"):
                return None
            start = f"/{secret}/"
            return self.path[len(start) :] if self.path.startswith(start) else None

        def reply(self, status: int, body: bytes, kind: str = "application/json", policy: str = "default-src 'none'") -> None:
            self.send_response(status)
            headers = {
                "Content-Type": f"{kind}; charset=utf-8",
                "Content-Length": str(len(body)),
                "Content-Security-Policy": policy,
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            }
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, value) -> None:
            self.reply(200, json.dumps(value).encode())

        def do_GET(self) -> None:
            path = self.allowed()
            if path == "":
                nonce = secrets.token_urlsafe(12)
                rules = f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; form-action 'none'"
                self.reply(200, PAGE.replace("NONCE", nonce).encode(), "text/html", rules + "; frame-ancestors 'none'")
            elif path == "quiz":
                self.send_json([{"prompt": clean(q.prompt), "options": [clean(o.text) for o in q.options], "code": tidy(q.code)} for q in quiz.questions])
            else:
                self.reply(404, b"{}")

        def do_POST(self) -> None:
            path = self.allowed()
            try:
                body = json.loads(self.rfile.read(max(0, min(int(self.headers.get("Content-Length", 0)), 1000))) or b"{}")
                if path == "answer":
                    index, choice = body["question"], body["choice"]
                    if type(index) is not int or type(choice) is not int or index < 0 or choice < 0:
                        raise ValueError
                    question = quiz.questions[index]
                    option = question.options[choice]
                    if given[index] is None:  # the first answer counts, also after a reload
                        given[index] = choice
                    note = clean(option.note) if choice != question.answer else ""
                    place = clean(f"{question.path}:{question.line}")
                    self.send_json(
                        {"answer": question.answer, "why": clean(question.why), "note": note, "place": place, "line": question.line, "code": tidy(question.code)}
                    )
                elif path == "done":
                    self.send_json({"again": look_again(quiz, given), "coverage": coverage(quiz)})
                    finished.set()
                else:
                    self.reply(404, b"{}")
            except (ValueError, KeyError, IndexError, TypeError):
                self.reply(400, b"{}")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        announce(f"http://127.0.0.1:{server.server_port}/{secret}/")
        while not finished.wait(0.5):  # short waits, so Ctrl+C also works on Windows
            pass
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return given


def tidy(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return [(n, clean(text)) for n, text in lines]
