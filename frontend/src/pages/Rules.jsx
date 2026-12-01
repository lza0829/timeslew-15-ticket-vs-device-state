import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Rules() {
  const [rules, setRules] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/钟规").then(setRules).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  if (!rules) return <div><h1>钟规</h1>{err && <div className="err">{err}</div>}</div>;
  return (
    <div>
      <h1>钟规</h1>
      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="mono">默认模式 {rules.default_mode}</div>
        <div className="mono">步进阈值 {rules.step_threshold_ms} ms</div>
        <div className="mono">拧速 {rules.slew_rate_ppm} ppm</div>
        <div className="mono">写戳跟随 {rules.stamp_follow}</div>
        <div className="mono">再开放行口径 {rules.reopen_policy}</div>
        <div className="row">
          <button onClick={() => api("/钟规", { method: "PATCH", body: JSON.stringify({ stamp_follow: rules.stamp_follow === "跟新钟" ? "跟旧钟" : "跟新钟" }) }).then(load).catch((e) => setErr(String(e.message || e)))}>切换写戳跟随</button>
          <button onClick={() => api("/钟规", { method: "PATCH", body: JSON.stringify({ default_mode: rules.default_mode === "缓变" ? "步进" : "缓变" }) }).then(load).catch((e) => setErr(String(e.message || e)))}>切换默认模式</button>
          <button className="primary" onClick={() => api("/钟规", { method: "PATCH", body: JSON.stringify({ reopen_policy: rules.reopen_policy === "听物理到站" ? "单行在途" : "听物理到站" }) }).then(load).catch((e) => setErr(String(e.message || e)))}>切换放行口径</button>
        </div>
        <p className="muted" style={{ marginBottom: 0, fontSize: "0.82rem" }}>
          听物理到站：local==target 再开即放行并自动收口旧单；单行在途：单未收口一律挡。两口径结论可在「对读屏」同屏对拍。
        </p>
      </div>
      {err && <div className="err">{err}</div>}
    </div>
  );
}
