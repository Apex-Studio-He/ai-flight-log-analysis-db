"""Time-scoped ArduPilot evidence. Never infer armed state from throttle alone."""
import math
import numpy as np
from signal_ai import AXES,examine,rnd,step_response


def lag(x,u,dt):
    if len(x)<2/dt or np.std(u)<3 or np.std(x)<1:
        return {"status":"insufficient_excitation"}
    # Center each overlapping slice independently.
    scores=[]
    for d in range(round(.3/dt)+1):
        a,b=x[d:],u[:len(u)-d]
        if min(np.std(a),np.std(b))>1e-5:
            scores.append((float(np.corrcoef(a,b)[0,1]),d))
    if not scores:
        return {"status":"insufficient_excitation"}
    score,d=max(scores)
    return dict(lag_ms=rnd(1000*d*dt) if score>=.5 else None,correlation=rnd(score),resolution_ms=rnd(dt*1000))


def select(rows,start,end):
    return np.asarray([row for row in rows if start<=row[0]<=end],dtype=float)


def summary(start,end,first,rates,attitudes,vibes,batteries,extra):
    info=dict(start_s=rnd(start-first),end_s=rnd(end-first),duration_s=rnd(end-start),
              vibration={},min_v={},attitude_rms_deg={},lag={},step_response={})
    a=select(rates,start,end)
    if len(a)>1:
        t=a[:,0]-first
        pairs={k:(a[:,1+i*2],a[:,2+i*2]) for i,k in enumerate(AXES)}
        sig=examine(t,pairs)
        info.update(tracking=sig["tracking"],rate_hz=sig["rate_hz"],gaps=sig["gaps"],samples=len(t))
        dt=float(np.median(np.diff(t)))
        if dt<=.0404 and not sig["gaps"]:
            info["lag"]={k:lag(x,u,dt) for k,(x,u) in pairs.items()}
            if dt<=.0101:
                info["step_response"]={k:step_response(t,x,u,100) for k,(x,u) in pairs.items()}
    a=select(attitudes,start,end)
    if len(a):
        err=(a[:,1::2]-a[:,2::2]+180)%360-180
        info["attitude_rms_deg"]=dict(zip(AXES,map(rnd,np.sqrt(np.mean(err**2,axis=0)))))
    for imu,rows in vibes.items():
        a=select(rows,start,end)
        if len(a):
            info["vibration"][str(imu)]=list(map(rnd,np.percentile(a[:,1:],95,axis=0)))
    thr=select(extra.get("CTUN.ThO",[]),start,end)
    hover=select(extra.get("CTUN.ThH",[]),start,end)
    if len(hover):
        info["hover"]=rnd(np.median(hover[:,1]),4)
    for ix,rows in batteries.items():
        v=select(rows,start,end)
        if len(v):
            info["min_v"][str(ix)]=rnd(min(v[:,1]))
            if ix==0 and len(thr)>=10 and len(v)>=10:
                # Require nearby samples rather than interpolating across telemetry gaps.
                idx=np.searchsorted(thr[:,0],v[:,0]).clip(1,len(thr)-1)
                idx-=np.abs(thr[idx-1,0]-v[:,0])<np.abs(thr[idx,0]-v[:,0])
                good=np.abs(thr[idx,0]-v[:,0])<=.2
                throttle=thr[idx,1]
                lo=v[good&(throttle>=.1)&(throttle<.35),1]
                hi=v[good&(throttle>=.65),1]
                if min(len(lo),len(hi))>=3:
                    info["voltage_sag_v"]=rnd(np.median(lo)-np.median(hi))
    return info


def attenuation(batches):
    out=[]
    for b in batches:
        if b["stage"]!="滤前" or not b.get("curve"):
            continue
        other=next((x for x in batches if x["sensor"]==b["sensor"] and x["axis"]==b["axis"]
                    and x["stage"]=="滤后" and x.get("curve")),None)
        if not other:
            continue
        n=min(len(b["curve"]),len(other["curve"]))
        x,y=[np.array(m["curve"][:n])[:,1] for m in (b,other)]
        k=int(np.argmax(x))
        if not x[k] or not np.linalg.norm(y):
            continue
        out.append(dict(sensor=b["sensor"],axis=b["axis"],peak_hz=b["curve"][k][0],
            band_max_hz=b["curve"][n-1][0],peak_residual_pct=rnd(100*y[k]/x[k]),
            attenuation_db=rnd(20*math.log10(np.linalg.norm(x)/np.linalg.norm(y)))))
    return out


def enrich(out,first,last,rates,attitudes,vibes,batteries,pid,extra):
    c=out["parameters"]
    intervals=out["arm_intervals"]
    args=(first,rates,attitudes,vibes,batteries,extra)
    # ARM timestamps in assess are relative; allow half a millisecond rounding.
    episodes=[]
    for period in intervals:
        end=period["end_s"]
        info=summary(first+period["start_s"]-.00049,last if end is None else first+end+.00049,*args)
        info.update(period)
        info["observed_s"]=rnd((last-first if end is None else end)-period["start_s"])
        episodes.append(info)
    out["armed_stats"]=episodes
    main=max(episodes,key=lambda x:x["observed_s"]) if episodes else summary(first,last,*args)
    out["analysis_scope"]="最长解锁段" if episodes else "全段，未确认解锁起点"
    if not episodes:
        out["notes"].append("未见明确解锁起点，未用油门推测在空时间。")
    out["primary"]=main
    for key in ("lag","step_response","voltage_sag_v"):
        if key in main:
            out[key]=main[key]
    out["controller_stats"]={}
    for name,fields in pid.items():
        rms={k:rnd(np.sqrt(np.mean(np.square(x))),6) for k,x in fields.items() if k!="Flags" and len(x)}
        total=sum(rms.get(k,0) for k in ("P","I","D","FF"))
        flags=np.array(fields.get("Flags",[]),dtype=int)
        out["controller_stats"][name]=dict(rms=rms,
            share_pct={k:rnd(100*rms[k]/total) for k in ("P","I","D","FF") if k in rms and total},
            limit_pct=rnd(100*np.mean((flags&1)>0)) if len(flags) else None,
            dmod_reduced_pct=rnd(100*np.mean(np.array(fields["Dmod"])<.99)) if fields.get("Dmod") else None)
    out["aux"]={}
    start=first+main["start_s"]
    end=first+main["end_s"] if main.get("end_s") is not None else last
    for k,rows in extra.items():
        a=select(rows,start,end)
        if not len(a):
            continue
        t,x=a.T
        if k=="PM.Load":
            x=x/10
        gaps=np.diff(t)
        out["aux"][k]=dict(samples=len(t),median=rnd(np.median(x),4),peak=rnd(max(x)),
            positive_pct=rnd(100*np.mean(x>0)),max_gap_s=rnd(max(gaps)) if len(gaps) else None,
            coverage_pct=rnd(100*(t[-1]-t[0])/max(end-start,1e-6)))
        if k.endswith(".RPM") and np.any(x>0):
            out["aux"][k]["observed_hz"]=list(map(rnd,np.percentile(x[x>0]/60,[10,90])))
    mode=c.get("INS_HNTCH_MODE")
    required={1:("CTUN.ThO",),3:(".RPM",),4:("FTN1.PkAvg",".PkX",".PkY",".PkZ")}.get(mode,())
    sources={k:v for k,v in out["aux"].items() if required and k.endswith(required)}
    good=bool(sources) and all(v["positive_pct"]>=90 and v["coverage_pct"]>=80
                             and v["max_gap_s"] is not None and v["max_gap_s"]<=1 for v in sources.values())
    hover=c.get("MOT_THST_HOVER",main.get("hover"))
    ref=c.get("INS_HNTCH_REF")
    out["notch_source"]=dict(mode=mode,channels=list(sources),observed_continuous=good,
         hover_minus_ref=rnd(hover-ref,4) if mode==1 and hover is not None and ref is not None else None,
         advice="核对各时刻中心频率与频谱峰，不以数据存在证明覆盖。" if good else
         {1:"复核油门输出、悬停参考与掉点。",3:"逐路核对 ESC 转速与有效覆盖，不据缺测提高带宽。",
          4:"核对 FFT 主峰、信噪比、采样带宽与处理器负载。"}.get(mode,"核对静态配置或其他转速来源。"))
    out["attenuation"]=attenuation(out["gyro_batches"])
    if out["attenuation"]:
        out["notes"].append("频谱按全段同 IMU、同轴、共同带宽统计，批次不保证同时采集。衰减包括完整滤波链。")
