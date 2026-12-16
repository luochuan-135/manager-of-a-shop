<template>
  <div class="chat-page">
    <div class="auth-bar">
      <span class="auth-status">{{ authStatus }}</span>
      <input
        v-model="apiToken"
        type="password"
        autocomplete="off"
        placeholder="输入 APP_API_TOKEN 换取短期 JWT"
        @keyup.enter="login"
      />
      <button @click="login" :disabled="loginLoading">
        {{ loginLoading ? "登录中..." : "登录" }}
      </button>
      <button v-if="jwtToken" @click="logout">退出</button>
    </div>
    <!-- 消息区 -->
    <div ref="messagesEl" class="messages">
      <div
        v-for="(msg, index) in messages"
        :key="index"
        :class="['message-row', msg.role]"
      >
        <div v-if="msg.role === 'assistant'" class="avatar">🤖</div>

        <div class="bubble">
          <!-- 文本 -->
          <div v-if="msg.type === 'text'">
            {{ msg.content }}
          </div>

          <!-- 步骤 -->
          <div v-else-if="msg.type === 'steps'" class="steps">
            <div v-for="(step, sIdx) in msg.steps" :key="sIdx" class="step">
              <span class="dot" :class="step.status"></span>
              <span>{{ step.text }}</span>
            </div>
          </div>

          <!-- 表格 -->
          <div v-else-if="msg.type === 'table'" class="table-wrap">
            <table class="result-table">
              <thead>
                <tr>
                  <th v-for="col in msg.columns" :key="col">
                    {{ col }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, rIdx) in msg.rows" :key="rIdx">
                  <td v-for="col in msg.columns" :key="col">
                    {{ row[col] }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 错误 -->
          <div v-else-if="msg.type === 'error'" class="error-text">
            {{ msg.content }}
          </div>
        </div>

        <div v-if="msg.role === 'user'" class="avatar">🧑</div>
      </div>
      <div class="messages-bottom-spacer"></div>
    </div>

    <!-- 悬浮输入框 -->
    <div class="input-wrapper">
      <div class="input-box">
        <input
          v-model="question"
          @keyup.enter="sendQuestion"
          placeholder="请输入你的问题..."
        />
        <button @click="sendQuestion" :disabled="loading">
          {{ loading ? "执行中..." : "发送" }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { nextTick, ref } from "vue";

const API_URL = "/api/query";
const LOGIN_URL = "/api/login";
const JWT_KEY = "dataagent_jwt";
const JWT_EXP_KEY = "dataagent_jwt_exp";

const question = ref("");
const loading = ref(false);
const messages = ref([]);
const messagesEl = ref(null);

// B10: 不把 JWT_SECRET 放前端；只用 APP_API_TOKEN 换短期 JWT。
const apiToken = ref("");
const loginLoading = ref(false);
const jwtToken = ref(localStorage.getItem(JWT_KEY) || "");
const jwtExpiresAt = ref(Number(localStorage.getItem(JWT_EXP_KEY) || 0));
const authStatus = ref(jwtToken.value ? "已登录" : "未登录");
const threadId = ref("");

function clearAuth() {
  jwtToken.value = "";
  jwtExpiresAt.value = 0;
  threadId.value = "";
  localStorage.removeItem(JWT_KEY);
  localStorage.removeItem(JWT_EXP_KEY);
  authStatus.value = "未登录";
}

function logout() {
  clearAuth();
}

async function login() {
  const raw = apiToken.value.trim();
  if (!raw) {
    authStatus.value = "请输入访问令牌";
    return;
  }
  loginLoading.value = true;
  try {
    const resp = await fetch(LOGIN_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_token: raw }),
    });
    if (!resp.ok) {
      authStatus.value = resp.status === 401 ? "访问令牌无效" : `登录失败 (${resp.status})`;
      return;
    }
    const data = await resp.json();
    if (!data.access_token) throw new Error("登录响应缺少 access_token");
    jwtToken.value = data.access_token;
    jwtExpiresAt.value = Number(data.expires_at || 0);
    localStorage.setItem(JWT_KEY, jwtToken.value);
    localStorage.setItem(JWT_EXP_KEY, String(jwtExpiresAt.value));
    apiToken.value = "";
    authStatus.value = "已登录";
  } catch (e) {
    authStatus.value = e?.message || "登录失败";
  } finally {
    loginLoading.value = false;
  }
}

function scrollToBottom() {
  const el = messagesEl.value;
  if (!el) return;
  el.scrollTop = el.scrollHeight;
}

async function sendQuestion() {
  if (!question.value || loading.value) return;
  if (!jwtToken.value || (jwtExpiresAt.value && Date.now() >= jwtExpiresAt.value * 1000)) {
    clearAuth();
    messages.value.push({
      role: "assistant",
      type: "error",
      content: "登录已过期或尚未登录，请在上方输入访问令牌并登录",
    });
    return;
  }

  const q = question.value;
  question.value = "";
  loading.value = true;

  messages.value.push({ role: "user", type: "text", content: q });

  const stepIndex =
    messages.value.push({
      role: "assistant",
      type: "steps",
      steps: [],
    }) - 1;

  await nextTick();
  scrollToBottom();

  try {
    const response = await fetch(API_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${jwtToken.value}`,
      },
      // ✅ 这里已由 question 改为 query
      body: JSON.stringify(threadId.value ? { query: q, thread_id: threadId.value } : { query: q }),
    });
    const sid = response.headers?.get?.("X-Thread-ID");
    if (sid) threadId.value = sid;

    if (response.status === 401) {
      clearAuth();
      messages.value.push({
        role: "assistant",
        type: "error",
        content: "登录已过期或令牌无效，请在上方重新登录",
      });
      return;
    }
    if (response.status === 429) {
      messages.value.push({
        role: "assistant",
        type: "error",
        content: "请求过于频繁（429），请稍后再试",
      });
      return;
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);

    if (!response.body) throw new Error("服务器未返回流");

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const events = buffer.split("\n\n");
      buffer = events.pop();

      for (const evt of events) {
        const line = evt.trim();
        if (!line.startsWith("data:")) continue;

        let data;
        try {
          data = JSON.parse(line.replace(/^data:\s*/, ""));
        } catch {
          continue;
        }

        const steps = messages.value[stepIndex].steps;

        if (data.stage) {
          const last = steps.at(-1);
          if (last && last.status === "running") last.status = "success";
          steps.push({ text: data.stage, status: "running" });
        } else if (data.error || data.error_code) {
          const last = steps.at(-1);
          if (last) last.status = "error";
          messages.value.push({
            role: "assistant",
            type: "error",
            content: data.message || data.error || "查询失败，请稍后重试。",
          });
        } else if (Array.isArray(data.result)) {
          const last = steps.at(-1);
          if (last) last.status = "success";
          messages.value.push({
            role: "assistant",
            type: "table",
            columns: Object.keys(data.result[0] || {}),
            rows: data.result,
          });
        }

        await nextTick();
        scrollToBottom();
      }
    }
  } catch (e) {
    messages.value.push({
      role: "assistant",
      type: "error",
      content: e?.message || "请求失败",
    });
  } finally {
    loading.value = false;
    await nextTick();
    scrollToBottom();
  }
}
</script>

<style scoped>
/* 覆盖 Vite 默认居中 */
:global(html),
:global(body) {
  height: 100%;
  margin: 0;
}
:global(body) {
  display: block !important;
  place-items: unset !important;
}
:global(#app) {
  height: 100%;
  max-width: none !important;
  margin: 0 !important;
  padding: 0 !important;
}

/* 页面 */
.chat-page {
  height: 100%;
  overflow: hidden;
  background: #fff;
}

/* 消息区 */
.messages {
  height: 100%;
  overflow-y: auto;
  padding: 20px 20% 160px;
}

.message-row {
  display: flex;
  margin-bottom: 14px;
}
.message-row.assistant {
  justify-content: flex-start;
}
.message-row.user {
  justify-content: flex-end;
}

.avatar {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: #f3f4f6;
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0 10px;
}

.bubble {
  max-width: min(820px, 72%);
  padding: 12px 14px;
  border-radius: 12px;
  background: #f5f5f5;
}
.message-row.user .bubble {
  background: #e6f4ff;
}

/* 步骤 */
.steps {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.step {
  display: flex;
  align-items: center;
  gap: 8px;
}
.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}
.dot.running {
  background: #f1c40f;
}
.dot.success {
  background: #2ecc71;
}
.dot.error {
  background: #e74c3c;
}

/* 表格 */
.table-wrap {
  max-width: 100%;
  overflow-x: auto;
}

.result-table {
  width: max-content;
  min-width: 100%;
  table-layout: auto;
  border-collapse: collapse;
}

.result-table th,
.result-table td {
  border: 1px solid #ddd;
  padding: 6px 12px;
  white-space: nowrap;
  font-size: 13px;
  text-align: left;
}

.result-table th {
  background: #fafafa;
  font-weight: 600;
  position: sticky;
  top: 0;
  z-index: 1;
}

/* 错误 */
.error-text {
  color: #e74c3c;
  font-weight: 600;
}

/* 悬浮输入框 */
.input-wrapper {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 24px;
  display: flex;
  justify-content: center;
  padding: 0 16px;
  pointer-events: none;
}

.input-box {
  pointer-events: auto;
  width: 100%;
  max-width: 720px;
  display: flex;
  gap: 12px;
  padding: 14px 16px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.95);
  backdrop-filter: blur(10px);
  border: 1px solid rgba(0, 0, 0, 0.08);
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.12);
}

.input-box input {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  font-size: 15px;
}

.input-box button {
  padding: 8px 18px;
  border-radius: 999px;
  border: none;
  background: linear-gradient(135deg, #409eff, #66b1ff);
  color: #fff;
  cursor: pointer;
}
.input-box button:disabled {
  opacity: 0.5;
}

.messages-bottom-spacer {
  height: 200px;
}

/* B10：固定登录条，不占聊天区高度；不展示 JWT_SECRET。 */
.auth-bar {
  position: fixed;
  top: 10px;
  right: 18px;
  z-index: 50;
  display: flex;
  align-items: center;
  gap: 8px;
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 999px;
  padding: 6px 10px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.08);
  font-size: 13px;
}
.auth-status { color: #606266; white-space: nowrap; }
.auth-bar input {
  width: 190px;
  border: 1px solid #dcdfe6;
  border-radius: 999px;
  padding: 5px 10px;
  font-size: 12px;
  outline: none;
}
.auth-bar button {
  border: none;
  border-radius: 999px;
  padding: 5px 12px;
  cursor: pointer;
  background: linear-gradient(135deg, #409eff, #66b1ff);
  color: #fff;
}
.auth-bar button:disabled { opacity: 0.5; }
</style>
