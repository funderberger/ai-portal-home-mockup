import json
import ssl
import sys
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8080
DEFAULT_PORTAL_URL = "https://neiro.fundmic.ru"
ASSISTANT_GUID = "2beb9892-a090-476e-981b-d7e0c5037b8a"

SRC_HTML = Path("index.html")
OUT_HTML = Path("index_smart_chat.html")

INJECT_BLOCK = f"""
<style>
  .api-badge{{
    display:inline-flex;align-items:center;gap:7px;height:34px;padding:0 12px;
    border-radius:10px;border:1px solid var(--line);background:transparent;
    color:var(--muted);font-size:12.5px;cursor:pointer;margin-left:auto;
  }}
  .api-badge:hover{{background:var(--hover);color:var(--ink)}}
  .api-badge__dot{{width:8px;height:8px;border-radius:50%;background:var(--amber);flex:none}}
  .api-badge.is-ok .api-badge__dot{{background:var(--green)}}
  .api-badge.is-err .api-badge__dot{{background:var(--danger)}}
  .chat.is-side-hidden .api-badge{{margin-left:auto}}
  .chat.is-side-hidden .chat__show-side{{margin-left:8px}}
  .api-help{{margin:8px 0 0;font-size:12px;line-height:1.45;color:var(--muted)}}
</style>

<div class="modal" id="apiModal">
  <div class="modal__card">
    <h3 class="modal__title">Подключение к ИИ-порталу</h3>

    <label class="modal__label" for="apiBaseUrl">Адрес портала</label>
    <input class="modal__input" id="apiBaseUrl" type="url" placeholder="https://neiro.fundmic.ru">

    <label class="modal__label" for="apiToken">API-токен (Bearer)</label>
    <input class="modal__input" id="apiToken" type="password" placeholder="Вставьте секретный ключ токена" autocomplete="off">
    <p class="api-help">Токен хранится только локально в вашем браузере (localStorage).</p>

    <label class="modal__label" for="apiAssistantGuid">GUID ассистента</label>
    <input class="modal__input" id="apiAssistantGuid" type="text">

    <div class="modal__foot">
      <button class="btn-ghost" type="button" id="apiCancel">Отмена</button>
      <button class="btn-primary" type="button" id="apiSave">Сохранить</button>
    </div>
  </div>
</div>

<script>
(() => {{
  const CFG_KEY = 'sherpa-smart-chat-cfg';
  const DEFAULT_CFG = {{
    baseUrl: '{DEFAULT_PORTAL_URL}',
    token: '',
    assistantGuid: '{ASSISTANT_GUID}',
  }};

  const loadCfg = () => {{
    try {{ return {{ ...DEFAULT_CFG, ...(JSON.parse(localStorage.getItem(CFG_KEY)) || {{}}) }}; }}
    catch (e) {{ return {{ ...DEFAULT_CFG }}; }}
  }};
  let cfg = loadCfg();
  const saveCfg = next => {{
    cfg = {{ ...cfg, ...next }};
    try {{ localStorage.setItem(CFG_KEY, JSON.stringify(cfg)); }} catch (e) {{}}
  }};

  /* --- модалка настроек API --- */
  const apiModal = document.getElementById('apiModal');
  const inpUrl = document.getElementById('apiBaseUrl');
  const inpToken = document.getElementById('apiToken');
  const inpGuid = document.getElementById('apiAssistantGuid');
  let afterSaveCb = null;

  const openApiSettings = (cb = null) => {{
    afterSaveCb = cb;
    inpUrl.value = cfg.baseUrl;
    inpToken.value = cfg.token;
    inpGuid.value = cfg.assistantGuid;
    apiModal.classList.add('is-open');
    inpToken.focus();
  }};
  const closeApiSettings = () => {{ apiModal.classList.remove('is-open'); afterSaveCb = null; }};

  document.getElementById('apiCancel').addEventListener('click', closeApiSettings);
  apiModal.addEventListener('click', e => {{ if (e.target === apiModal) closeApiSettings(); }});
  document.getElementById('apiSave').addEventListener('click', () => {{
    saveCfg({{
      baseUrl: (inpUrl.value.trim() || DEFAULT_CFG.baseUrl).replace(/\\/+$/, ''),
      token: inpToken.value.trim(),
      assistantGuid: inpGuid.value.trim() || DEFAULT_CFG.assistantGuid,
    }});
    const cb = afterSaveCb;
    closeApiSettings();
    updateBadge();
    showToast('Настройки API сохранены');
    if (cb) cb();
  }});

  /* привязываем пункт «Настройки» в левом меню */
  document.querySelectorAll('.sidebar .nav__item').forEach(el => {{
    const lbl = el.querySelector('.nav__label');
    if (lbl && lbl.textContent.trim() === 'Настройки') {{
      el.removeAttribute('data-soon');
      el.addEventListener('click', e => {{
        e.preventDefault();
        e.stopImmediatePropagation();
        openApiSettings();
      }}, true);
    }}
  }});

  /* бейдж статуса API в шапке чата */
  const chatBar = document.querySelector('.chat__bar');
  const badge = document.createElement('button');
  badge.type = 'button';
  badge.className = 'api-badge';
  badge.innerHTML = '<span class="api-badge__dot"></span><span class="api-badge__text"></span>';
  badge.addEventListener('click', () => openApiSettings());
  const showSideBtn = document.getElementById('chatSideShow');
  chatBar.insertBefore(badge, showSideBtn);

  const SMART_NAME = 'Умный чат с памятью';
  let isSmartMode = false;
  let activeThreadGuid = null;
  let assistantInfo = null;
  let isSending = false;

  const updateBadge = (state = '', label = '') => {{
    badge.classList.remove('is-ok', 'is-err');
    if (state) badge.classList.add(state);
    const txt = badge.querySelector('.api-badge__text');
    if (label) {{ txt.textContent = label; return; }}
    if (!cfg.token) {{ txt.textContent = 'Указать API-токен'; return; }}
    if (activeThreadGuid) {{
      badge.classList.add('is-ok');
      txt.textContent = 'API · чат ' + activeThreadGuid.slice(0, 8);
    }} else {{
      badge.classList.add('is-ok');
      txt.textContent = 'API · готов';
    }}
  }};
  updateBadge();

  /* --- транспорт к Sherpa AI Server API --- */
  const useSameOrigin = location.protocol === 'http:' || location.protocol === 'https:';
  async function apiFetch(path, options = {{}}) {{
    const url = useSameOrigin ? path : (cfg.baseUrl + path);
    const headers = {{
      'Accept': 'application/json',
      ...(options.body ? {{ 'Content-Type': 'application/json' }} : {{}}),
      ...(cfg.token ? {{ 'Authorization': 'Bearer ' + cfg.token }} : {{}}),
      ...(useSameOrigin ? {{ 'X-Portal-Base': cfg.baseUrl }} : {{}}),
      ...(options.headers || {{}}),
    }};
    const res = await fetch(url, {{ ...options, headers }});
    const raw = await res.text();
    let json = null;
    try {{ json = raw ? JSON.parse(raw) : null; }} catch (e) {{}}
    if (!res.ok) {{
      const msg = json?.error?.message || json?.message || raw || ('HTTP ' + res.status);
      throw new Error(msg + ' (HTTP ' + res.status + ')');
    }}
    return json;
  }}

  function extractText(content) {{
    if (!content) return '';
    if (typeof content === 'string') return content;
    if (content.text && typeof content.text.value === 'string') return content.text.value;
    if (typeof content.text === 'string') return content.text;
    if (typeof content.value === 'string') return content.value;
    if (Array.isArray(content)) return content.map(extractText).filter(Boolean).join('\\n');
    return JSON.stringify(content, null, 2);
  }}

  async function ensureAssistantInfo() {{
    if (assistantInfo && assistantInfo.guid === cfg.assistantGuid) return assistantInfo;
    try {{
      const r = await apiFetch('/api/v1/assistants/' + cfg.assistantGuid);
      assistantInfo = r?.data || {{ guid: cfg.assistantGuid, ai_request: 0 }};
    }} catch (e) {{
      assistantInfo = {{ guid: cfg.assistantGuid, ai_request: 0 }};
    }}
    return assistantInfo;
  }}

  async function createSmartThread() {{
    const res = await apiFetch('/api/v1/threads', {{
      method: 'POST',
      body: JSON.stringify({{ assistant_guid: cfg.assistantGuid, title: null }}),
    }});
    const guid = res?.data?.guid;
    if (!guid) throw new Error('Сервер не вернул GUID треда');
    return guid;
  }}

  async function loadThreadMessages(threadGuid) {{
    const res = await apiFetch(
      '/api/v1/threads/' + threadGuid + '/messages?sort[field]=id&sort[order]=asc&pagination[per_page]=100'
    );
    return Array.isArray(res?.data) ? res.data : [];
  }}

  const sleep = ms => new Promise(r => setTimeout(r, ms));

  async function openSmartChat(existingThreadGuid = null, existingTitle = '') {{
    isSmartMode = true;
    activeThreadGuid = existingThreadGuid;
    showPage('page-chat');
    goAllItem.classList.remove('is-active');
    window.scrollTo(0, 0);

    const agentLabel = assistantInfo?.name || SMART_NAME;
    setAgent(agentLabel);
    document.getElementById('chatAgentHint').textContent =
      'Умный чат с памятью · подключён к ИИ-порталу по API';
    chatMsgs.innerHTML = '';
    chatInput.value = '';
    showConversation(!!existingThreadGuid);
    markDialog(existingTitle);
    chatInput.focus();

    if (!cfg.token) {{
      updateBadge('', 'Указать API-токен');
      openApiSettings(() => openSmartChat(existingThreadGuid, existingTitle));
      return;
    }}

    if (existingThreadGuid) {{
      updateBadge('is-ok', 'Загрузка истории…');
      try {{
        const msgs = await loadThreadMessages(existingThreadGuid);
        msgs.forEach(m => {{
          if (m.role === 'user' || m.role === 'assistant') {{
            const txt = extractText(m.content).trim();
            if (txt) addMsg(m.role === 'user' ? 'me' : 'ai', txt);
          }}
        }});
        updateBadge();
      }} catch (err) {{
        updateBadge('is-err', 'Ошибка API');
        showToast('Не удалось загрузить историю: ' + err.message);
      }}
      return;
    }}

    updateBadge('', 'Создаю чат…');
    try {{
      const info = await ensureAssistantInfo();
      if (info?.name) setAgent(info.name);
      activeThreadGuid = await createSmartThread();
      updateBadge();
      showToast('Создан новый умный чат с памятью');
    }} catch (err) {{
      activeThreadGuid = null;
      updateBadge('is-err', 'Ошибка подключения');
      showToast('Ошибка создания чата: ' + err.message);
    }}
  }}

  document.getElementById('page-main').addEventListener('click', () => {{ isSmartMode = false; activeThreadGuid = null; }}, true);
  document.querySelectorAll('#assistantsList .submenu__item, #csideAgents .cside__agent').forEach(el => {{
    el.addEventListener('click', () => {{ isSmartMode = false; activeThreadGuid = null; }}, true);
  }});

  ['sideNew', 'csideNew'].forEach(id => {{
    const btn = document.getElementById(id);
    if (btn) btn.addEventListener('click', e => {{
      e.preventDefault();
      e.stopImmediatePropagation();
      openSmartChat();
    }}, true);
  }});
  const plusBtn = document.querySelector('#assistantsToggle .nav__plus');
  if (plusBtn) plusBtn.addEventListener('click', e => {{
    e.preventDefault();
    e.stopImmediatePropagation();
    openSmartChat();
  }}, true);

  document.getElementById('composer').addEventListener('submit', async e => {{
    if (!isSmartMode) return;
    e.preventDefault();
    e.stopImmediatePropagation();

    const text = chatInput.value.trim();
    if (!text) return chatInput.focus();
    if (isSending) return;

    if (!cfg.token) {{
      openApiSettings();
      return;
    }}

    isSending = true;
    const isFirstMessage = chatMsgs.hidden;
    let sidebarRow = null;

    if (isFirstMessage) {{
      showConversation(true);
      sidebarRow = document.createElement('div');
      sidebarRow.className = 'cside__row';
      sidebarRow.textContent = text.length > 48 ? text.slice(0, 48) + '…' : text;
      csideList.prepend(sidebarRow);
      markDialog(sidebarRow.textContent);
    }}

    addMsg('me', text);
    chatInput.value = '';
    const typing = addMsg('ai', 'Отправляю запрос…', 'msg--typing');
    const setTyping = t => {{ typing.querySelector('.msg__text').textContent = t; chatBody.scrollTop = chatBody.scrollHeight; }};

    try {{
      if (!activeThreadGuid) {{
        setTyping('Создаю диалог на портале…');
        activeThreadGuid = await createSmartThread();
        updateBadge();
      }}
      if (sidebarRow) {{
        const boundGuid = activeThreadGuid;
        sidebarRow.addEventListener('click', () => openSmartChat(boundGuid, sidebarRow.textContent));
      }}

      /* 1. Сохраняем сообщение пользователя в треде */
      const msgRes = await apiFetch('/api/v1/threads/' + activeThreadGuid + '/messages', {{
        method: 'POST',
        body: JSON.stringify({{
          role: 'user',
          content: {{ type: 'text', text: {{ value: text, annotations: [] }} }},
        }}),
      }});

      const userMsgId = msgRes?.data?.id || 0;
      const userMsgGuid = msgRes?.data?.guid;
      const blocked = msgRes?.meta?.moderation?.status === 'blocked' || msgRes?.meta?.retrieval?.ai_request === false;

      if (!blocked) {{
        /* 2. Создаём run */
        setTyping('Ассистент думает…');
        const runBody = {{ type: 'chat' }};
        if (userMsgGuid) runBody.expected_user_message_guid = userMsgGuid;
        const runRes = await apiFetch('/api/v1/threads/' + activeThreadGuid + '/runs', {{
          method: 'POST',
          body: JSON.stringify(runBody),
        }});
        const runGuid = runRes?.data?.guid;
        if (!runGuid) throw new Error('Не получен GUID запуска (run)');

        /* 3. Для обычных ассистентов запускаем execute_async; для внешних (ai_request=0) ждём агента */
        const info = await ensureAssistantInfo();
        const isExternal = Number(info?.ai_request) === 0 || msgRes?.meta?.moderation?.ai_request === false;
        if (!isExternal) {{
          await apiFetch('/api/v1/threads/' + activeThreadGuid + '/runs/' + runGuid + '/execute_async', {{
            method: 'POST',
            body: JSON.stringify({{}}),
          }});
        }}

        /* 4. Ждём завершения run */
        const deadline = Date.now() + 180000;
        let finalStatus = 'waiting';
        while (Date.now() < deadline) {{
          await sleep(1200);
          const st = await apiFetch('/api/v1/threads/' + activeThreadGuid + '/runs/' + runGuid);
          finalStatus = st?.data?.status;
          if (finalStatus === 'in_progress') setTyping('Ассистент работает…');
          if (finalStatus === 'completed' || finalStatus === 'chat_completed') break;
          if (finalStatus === 'error' || finalStatus === 'cancelled') {{
            throw new Error(st?.data?.last_error || ('Запуск завершился со статусом: ' + finalStatus));
          }}
        }}
        if (finalStatus !== 'completed' && finalStatus !== 'chat_completed') {{
          throw new Error('Превышено время ожидания ответа от ассистента');
        }}
      }}

      /* 5. Читаем ответ ассистента из треда */
      const allMsgs = await loadThreadMessages(activeThreadGuid);
      const lastAssistant = [...allMsgs].reverse().find(m => m.role === 'assistant' && (!userMsgId || (m.id || 0) > userMsgId));
      const replyText = lastAssistant ? extractText(lastAssistant.content).trim() : '';

      typing.classList.remove('msg--typing');
      setTyping(replyText || 'Ассистент завершил работу без текстового ответа.');
      updateBadge();

      /* 6. В фоне генерируем заголовок треда после первого сообщения */
      if (isFirstMessage && activeThreadGuid) {{
        apiFetch('/api/v1/threads/' + activeThreadGuid + '/generate_title', {{ method: 'POST' }})
          .then(r => {{
            const title = r?.data?.title;
            if (title && sidebarRow) {{ sidebarRow.textContent = title; markDialog(title); }}
          }})
          .catch(() => {{}});
      }}
    }} catch (err) {{
      typing.classList.remove('msg--typing');
      setTyping('Ошибка: ' + err.message);
      updateBadge('is-err', 'Ошибка API');
    }} finally {{
      isSending = false;
    }}
  }}, true);
}})();
</script>
"""


def build_html():
    if not SRC_HTML.exists():
        print(f"Ошибка: рядом со скриптом не найден файл {SRC_HTML}")
        sys.exit(1)
    html = SRC_HTML.read_text(encoding="utf-8")
    idx = html.rfind("</body>")
    if idx == -1:
        print("Ошибка: в index.html не найден тег </body>")
        sys.exit(1)
    patched = html[:idx] + INJECT_BLOCK + "\n" + html[idx:]
    OUT_HTML.write_text(patched, encoding="utf-8")
    print(f"Готово: создан {OUT_HTML} (исходный {SRC_HTML} не изменён)")


class PortalHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{self.command}] {self.path}")

    def _proxy(self):
        base = self.headers.get("X-Portal-Base", DEFAULT_PORTAL_URL).rstrip("/")
        target = base + self.path
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length > 0 else None

        headers = {"Connection": "close", "User-Agent": "Mozilla/5.0"}
        for h in ("Authorization", "Content-Type", "Accept"):
            if self.headers.get(h):
                headers[h] = self.headers.get(h)

        ctx = ssl.create_default_context()
        try:
            ctx.options |= getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0x80)
        except Exception:
            pass

        openers = [
            urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx)),
            urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx)),
        ]

        last_err = None
        for opener in openers:
            req = urllib.request.Request(target, data=body, headers=headers, method=self.command)
            try:
                with opener.open(req, timeout=120) as resp:
                    data = resp.read()
                    self.send_response(resp.status)
                    self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json; charset=utf-8"))
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
            except urllib.error.HTTPError as e:
                data = e.read()
                self.send_response(e.code)
                self.send_header("Content-Type", e.headers.get("Content-Type", "application/json; charset=utf-8"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            except Exception as e:
                last_err = e

        data = json.dumps({"success": False, "error": {"message": str(last_err)}}, ensure_ascii=False).encode("utf-8")
        self.send_response(502)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._proxy()
        data = OUT_HTML.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        return self._proxy()

    def do_PUT(self):
        return self._proxy()

    def do_PATCH(self):
        return self._proxy()

    def do_DELETE(self):
        return self._proxy()


if __name__ == "__main__":
    build_html()
    url = f"http://127.0.0.1:{PORT}"
    print(f"Запущено на {url} (Ctrl+C для остановки)")
    webbrowser.open(url)
    ThreadingHTTPServer(("127.0.0.1", PORT), PortalHandler).serve_forever()