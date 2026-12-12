"""Stage 1 - Director. script.txt -> plan.json (one entry per scene) via LLM, validated; heuristic fallback if no LLM/invalid.
Each scene: text, mood, icons[{en, at(0-1 fraction of the sentence)}], footage_query(en), camera, gesture, keywords(bn)."""
import json, os, re, sys
from common import http, jsave, split_keys, with_keys
SCHEMA = '{"scenes":[{"text":"<bangla sentence, unchanged>","mood":"calm|tense|happy|sad|curious","footage_query":"<2-3 english words, concrete filmable scene>","icons":[{"en":"<single english noun, e.g. phone, brain, clock>","at":0.0}],"camera":"push|pull|pan|none","gesture":"point|count|wave|thumbs_up|none","keywords":["<1-3 key bangla words from text>"]}]}'
STORY_SCHEMA = '{"kind":"story","cast":[{"id":"rafi","name":"<bangla name>","role":"hero|friend|elder|female|child","outfit":"panjabi|saree|shirt|jacket|jersey|uniform","gender":"male|female"}],"scenes":[{"text":"<bangla sentence, unchanged>","place":"dhaka|city|road|highway|bridge|village|room|railway|airport|forest|mountain|ocean|field|historic|lab|abstract","time":"dawn|day|dusk|night","weather":"none|fog|rain|storm|snow","traffic":0,"present":["<cast ids in this shot>"],"speaker":"<cast id or narrator>","dialogue":[{"speaker":"<id>","text":"<spoken words>"}],"framing":"wide|medium|close_up","camera":"push|pull|pan|none","mood":"calm|tense|happy|sad|curious","map":null,"keywords":["<bangla key words>"]}]}'
def llm(script, story=False):
    if story:
        prompt = ("তুমি অ্যানিমেটেড গল্পের ডিরেক্টর। স্ক্রিপ্টের চরিত্রদের cast তালিকা করো (স্থায়ী id), তারপর বাক্য ধরে ভাগ করে প্রতি বাক্যে জায়গা, সময়, আবহাওয়া, কে কে ফ্রেমে, কে কথা বলছে, শট-ধরন দাও। "
                  "যেখানে যাত্রাপথ/ম্যাপ দরকার সেখানে map দাও: {\"from\":[lon,lat],\"to\":[lon,lat],\"pins\":[{\"lon\":..,\"lat\":..,\"label\":\"...\"}]} (বাংলাদেশের মধ্যে), নইলে null। শুধু JSON, স্কিমা: " + STORY_SCHEMA + "\n\nস্ক্রিপ্ট:\n" + script)
    else: prompt = ("তুমি ভিডিও ডিরেক্টর। নিচের স্ক্রিপ্ট বাক্য ধরে ভাগ করো। প্রতি বাক্যে ঐ মুহূর্তে পর্দায় কী দেখানো উচিত সেটা ইংরেজি কিওয়ার্ডে দাও। "
              "icons: ২-৩টি, বাক্যের অর্থ অনুযায়ী ক্রমে (at = বাক্যের কত অংশে আসবে)। footage_query: বাস্তব ফুটেজ খোঁজার ২-৩ ইংরেজি শব্দ। শুধু JSON দাও, স্কিমা: " + SCHEMA + "\n\nস্ক্রিপ্ট:\n" + script)
    if split_keys(os.getenv("GROQ_API_KEY", "")):
        try:
            body = {"model": os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"), "messages": [{"role": "user", "content": prompt}], "response_format": {"type": "json_object"}, "temperature": 0.4}
            r = with_keys("GROQ_API_KEY", lambda k: http("https://api.groq.com/openai/v1/chat/completions", {"Authorization": "Bearer " + k, "Content-Type": "application/json"}, 60, json.dumps(body).encode()))
            return json.loads(json.loads(r)["choices"][0]["message"]["content"])
        except Exception as e: print("groq failed, trying gemini:", type(e).__name__)
    if split_keys(os.getenv("GEMINI_API_KEY", "")):
        m = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
        body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4}}
        r = with_keys("GEMINI_API_KEY", lambda k: http(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={k}", {"Content-Type": "application/json"}, 60, json.dumps(body).encode()))
        return json.loads(json.loads(r)["candidates"][0]["content"]["parts"][0]["text"])
    return None
STORY_HINT = re.compile(r"[\"“”‘’]|বলল|বলে|বললো|জিজ্ঞেস|হেসে|দাঁড়িয়ে|গলি|সেতু|রাত|ভোর|কুয়াশা|বাইক|রাস্তা")
def is_story(script): return os.getenv("VIDEO_KIND") == "story" or (os.getenv("VIDEO_KIND") != "explainer" and len(STORY_HINT.findall(script)) >= 4)
PLACES = [("গলি|ঢাকা|মহল্লা|বাজার", "dhaka"), ("সেতু|ব্রিজ", "bridge"), ("হাইওয়ে|মহাসড়ক", "highway"), ("রাস্তা|সড়ক|বাইক", "road"), ("গ্রাম|মাঠ|নদী", "village"), ("ঘর|রুম|ঘরে|বিছানা", "room"), ("স্টেশন|ট্রেন", "railway"), ("বিমান", "airport"), ("পাহাড়", "mountain"), ("সমুদ্র", "ocean"), ("শহর", "city")]
def story_fallback(script):
    out = []; env = {"place": "dhaka", "time": "night"}
    for t in split(script):
        for rx, pl in PLACES:
            if re.search(rx, t): env["place"] = pl; break
        if re.search("রাত|রাতে", t): env["time"] = "night"
        elif re.search("ভোর", t): env["time"] = "dawn"
        elif re.search("দুপুর|সকাল|দিন", t): env["time"] = "day"
        elif re.search("সন্ধ্যা", t): env["time"] = "dusk"
        w = "fog" if re.search("কুয়াশা|ধোঁয়া", t) else "rain" if re.search("বৃষ্টি", t) else "none"
        out.append({"text": t, "place": env["place"], "time": env["time"], "weather": w, "traffic": 4 if env["place"] in ("dhaka", "road", "highway", "city") else 0, "present": ["hero"], "speaker": "hero", "dialogue": [],
                    "framing": ["wide", "medium", "close_up"][len(out) % 3], "camera": "push", "mood": "curious", "map": None, "keywords": sorted(re.findall(r"[\u0980-\u09FF]+", t), key=len, reverse=True)[:2]})
    return {"kind": "story", "cast": [{"id": "hero", "name": "", "role": "hero", "outfit": "jacket", "gender": "male"}], "scenes": out}
def split(script): return [s.strip() for s in re.split(r"(?<=[।!?\.])\s+|\n+", script) if len(s.strip()) > 1]
RULES = [("ফোন|মোবাইল|স্ক্রিন", "smartphone", "person using smartphone"), ("মস্তিষ্ক|ব্রেন|মন", "brain", "brain neuron"), ("ঘুম|রাত", "moon", "night city"), ("টাকা|দাম|খরচ", "coin", "money coins"),
         ("সময়|ঘণ্টা|মিনিট", "clock", "clock ticking"), ("মানুষ|বন্ধু|সবাই", "people", "crowd of people"), ("স্বাস্থ্য|শরীর", "heart", "healthy lifestyle"), ("বিপদ|ক্ষতি|সমস্যা", "warning", "storm clouds")]
def fallback(script):
    out = []
    for t in split(script):
        ic, q = "lightbulb", "abstract technology"
        for rx, i, fq in RULES:
            if re.search(rx, t): ic, q = i, fq; break
        ws = sorted(re.findall(r"[ঀ-৿]+", t), key=len, reverse=True)[:2]
        out.append({"text": t, "mood": "curious", "footage_query": q, "icons": [{"en": ic, "at": 0.0}], "camera": "push", "gesture": "none", "keywords": ws})
    return {"scenes": out}
def validate_story(plan, script):
    if not isinstance(plan, dict) or not isinstance(plan.get("scenes"), list): return None
    cast = [c for c in plan.get("cast", []) if isinstance(c, dict) and re.fullmatch(r"[a-z0-9_]{1,20}", str(c.get("id", "")))][:6] or [{"id": "hero", "name": "", "role": "hero", "outfit": "shirt", "gender": "male"}]
    ids = {c["id"] for c in cast}; sc = []
    for s in plan["scenes"]:
        if not isinstance(s, dict) or not str(s.get("text", "")).strip(): continue
        s["place"] = s.get("place") if s.get("place") in {p for _, p in PLACES} | {"abstract", "forest", "lab", "field", "historic"} else "abstract"
        s["time"] = s.get("time") if s.get("time") in ("dawn", "day", "dusk", "night") else "day"
        s["weather"] = s.get("weather") if s.get("weather") in ("none", "fog", "rain", "storm", "snow") else "none"
        s["present"] = [i for i in (s.get("present") or []) if i in ids][:4] or [cast[0]["id"]]
        s["speaker"] = s.get("speaker") if s.get("speaker") in ids else s["present"][0]
        s["dialogue"] = [x for x in (s.get("dialogue") or []) if isinstance(x, dict) and x.get("speaker") in ids and str(x.get("text", "")).strip()][:3]
        s["framing"] = s.get("framing") if s.get("framing") in ("wide", "medium", "close_up") else "medium"
        m = s.get("map"); s["map"] = m if isinstance(m, dict) and isinstance(m.get("from"), list) and isinstance(m.get("to"), list) else None
        s["traffic"] = max(0, min(int(s.get("traffic") or 0), 10)); s["keywords"] = [str(k) for k in (s.get("keywords") or [])][:3]; s.setdefault("mood", "calm"); s.setdefault("camera", "push")
        sc.append(s)
    return {"kind": "story", "cast": cast, "scenes": sc} if len(sc) >= max(1, len(split(script)) // 2) else None
def validate(plan, script):
    sc = plan.get("scenes") if isinstance(plan, dict) else None
    if not isinstance(sc, list) or not sc: return None
    good = []
    for s in sc:
        if not isinstance(s, dict) or not str(s.get("text", "")).strip(): continue
        s["icons"] = [i for i in (s.get("icons") or []) if isinstance(i, dict) and re.fullmatch(r"[a-z][a-z\- ]{1,30}", str(i.get("en", "")).lower())][:3]
        for i in s["icons"]: i["en"] = i["en"].lower(); i["at"] = min(max(float(i.get("at", 0) or 0), 0), 0.9)
        s["footage_query"] = re.sub(r"[^a-zA-Z ]", "", str(s.get("footage_query", ""))).strip() or "abstract background"
        s["keywords"] = [str(k) for k in (s.get("keywords") or [])][:3]; s.setdefault("mood", "curious"); s.setdefault("camera", "push"); s.setdefault("gesture", "none")
        good.append(s)
    return {"scenes": good} if len(good) >= max(1, len(split(script)) // 2) else None
if __name__ == "__main__":
    script = open(sys.argv[1], encoding="utf-8").read(); story = is_story(script); plan = None
    try:
        raw = llm(script, story) or {}; plan = validate_story(raw, script) if story else validate(raw, script)
    except Exception as e: print("director LLM failed:", e)
    if not plan: print("director: using heuristic fallback"); plan = story_fallback(script) if story else fallback(script)
    plan.setdefault("kind", "explainer"); jsave(sys.argv[2], plan); print("kind:", plan["kind"], "scenes:", len(plan["scenes"]))
