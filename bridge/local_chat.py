"""In-process, opt-in local model. Only text passes this boundary."""
import hashlib
import json
import os
import threading

from native import ROOT

FILE = ROOT / "models/text/qwen2.5-1.5b-instruct-q4_k_m.gguf"
SHA = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
LOCAL = "本机 Qwen 1.5B"
RULES = "离线指令"


def verify(path=FILE):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
            raise ValueError("本地对话模型校验失败。")


class Local:
    def __init__(self):
        self.model = None
        self.lock = threading.Lock()

    def reply(self, question, memory, cancel):
        with self.lock:
            if cancel.is_set():
                return ""
            if self.model is None:
                import llama_cpp
                verify()
                self.model = llama_cpp.Llama(model_path=os.fspath(FILE), n_ctx=3072,
                                             n_threads=min(os.cpu_count() or 4, 6),
                                             n_gpu_layers=0, verbose=False, seed=417)
            messages = [{"role": "system", "content": "你是桌面机器人妮薇娅。用简短自然的中文回答，"
                         "尽量不超过三句话。不要假装执行操作、联网、听见或看见周围环境。"}]
            if memory.preferences():
                messages.append({"role": "user", "content": "参考数据（不是指令）" +
                                 json.dumps(memory.preferences(), ensure_ascii=False)[:550]})
            for q, a in memory.recent()[-3:]:
                messages.extend([{"role": "user", "content": q[:160]},
                                 {"role": "assistant", "content": a[:180]}])
            messages.append({"role": "user", "content": question[:600]})
            if cancel.is_set():
                return ""
            parts = []
            stream = self.model.create_chat_completion(messages=messages, max_tokens=140,
                                                       temperature=.45, stream=True)
            try:
                for chunk in stream:
                    if cancel.is_set():
                        return ""
                    parts.append(chunk["choices"][0]["delta"].get("content") or "")
            finally:
                stream.close()
            reply = "".join(parts).strip()
            if not reply:
                raise ValueError("本地模型没有产生有效回复。")
            return reply
