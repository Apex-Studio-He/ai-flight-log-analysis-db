"""Separate quiet commands, reversals and spectrum evidence from whole-record statistics."""
from collections import defaultdict
import numpy as np
from signal_ai import rnd,AXES


def energy(x):
    return rnd(np.sqrt(np.mean(x*x)),4)


def power(x):
    hann=np.hanning(len(x))
    return 2*abs(np.fft.rfft((x-x.mean())*hann))**2/(len(x)*sum(hann*hann))


def quiet(t,pairs,channels,throttle,motors,maximum):
    if len(pairs)!=3 or throttle is None or len(t)<100 or t[-1]<3.5:
        return {}
    if throttle.min()<0 or throttle.max()>1000:
        return {}
    step=float(np.median(np.diff(t)))
    if step<=0 or step>0.003:
        return {}
    n=round(1/step)
    f=np.fft.rfftfreq(n,step)
    low=(f>=2)&(f<60)
    hi=(f>=60)&(f<=min(600,0.45/step))
    drive=np.max([abs(goal) for a,goal in pairs.values()],axis=0)
    tones=defaultdict(list)
    rows=defaultdict(list)
    bins=defaultdict(list)
    for start in np.arange(.75,t[-1]-1.75,1):
        a,b=np.searchsorted(t,[start,start+1])
        if b-a<0.9*n or np.max(np.diff(t[a:b]))>1.8*step:
            continue
        sl=slice(a,b)
        thr=throttle[sl]
        level=float(np.median(thr))
        if not (100<=level<800 and np.ptp(thr)<=120 and np.percentile(drive[sl],95)<=40):
            continue
        if any((v[sl]>=maximum).any() for v in motors):
            continue
        grid=start+np.arange(n)*step
        def ps(x):
            return power(np.interp(grid,t[sl],x[sl]))
        group=int(level//100)*10
        for axis,(actual,goal) in pairs.items():
            err=actual[sl]-goal[sl]
            e=power(np.interp(grid,t[sl],err))
            g=ps(actual)
            # A persistent narrow line must survive at two or more throttle bins.
            centers=np.flatnonzero(hi & (g>=np.roll(g,1)) & (g>np.roll(g,-1)))
            for k in centers[np.argsort(-g[centers])[:5]]:
                floor=np.median(g[max(1,k-10):k+11])
                if g[k]>max(floor*12,0.03) and g[k]>.04*g[hi].sum():
                    tones[axis].append((float(f[k]),group,start))
            item=dict(at=rnd(start),rms=energy(err),slow=rnd(np.sqrt(e[(f>=2)&(f<10)].sum())),
                      peak=rnd(f[low][e[low].argmax()],1),hf=rnd(np.sqrt(g[hi].sum()),4),
                      target=energy(goal[sl]))
            for channel,key in (("滤前","raw"),("D项","d")):
                if axis+channel in channels:
                    item[key]=rnd(np.sqrt(ps(channels[axis+channel])[hi].sum()),4)
            rows[axis].append(item)
            bins[axis,group].append(item)
    out={}
    for axis,items in rows.items():
        def stats(seq):
            return {k:rnd(np.median([v[k] for v in seq]),4) for k in seq[0] if k not in ("at","peak")}
        data=stats(items)
        peaks=np.array([i["peak"] for i in items])
        mode=max(peaks,key=lambda v:np.count_nonzero(abs(peaks-v)<=1.5))
        data.update(seconds=len(items),common_peak_hz=rnd(mode,1),
                    agreement=rnd(np.mean(abs(peaks-mode)<=1.5)),worst=max(items,key=lambda v:v["rms"]),
                    bins={str(group):dict(count=len(seq),**stats(seq)) for (ax,group),seq in bins.items() if ax==axis},
                    high_band=[60,rnd(f[hi][-1],1)])
        if data.get("raw",0)>0:
            data["ratio_pct"]=rnd(100*data["hf"]/data["raw"],1)
        strong=[]
        if len(items)>=8:
            for freq in sorted({round(v[0]) for v in tones[axis]}):
                hits=[row for row in tones[axis] if abs(row[0]-freq)<=2.5]
                unique=len({h[2] for h in hits})
                if unique/len(items)>=.5 and len({h[1] for h in hits})>=2 and all(abs(freq-q)>15 for q in strong):
                    strong.append(freq)
        data["persistent_hz"]=strong
        out[axis]=data
    return out


def releases(t,pairs):
    """Detect sustained fast commands ending near neutral; exclude subsequent active commands."""
    if len(t)<12 or np.median(np.diff(t))>.012:
        return {}
    out={}
    for axis,(actual,goal) in pairs.items():
        results=[]
        for i in np.flatnonzero((abs(goal[1:])<=20)&(abs(goal[:-1])>20))+1:
            if t[i]<.6 or t[i]+.55>t[-1]:
                continue
            a,b,c,d=np.searchsorted(t,t[i]+np.array([-.18,-.03,.035,.38]))
            if b<=a or d<=c or i>=c or np.diff(t[a:d]).max()>.025:
                continue
            before=float(np.median(goal[a:b]))
            if abs(before)<100 or np.max(abs(goal[i:d]))>30 or np.median(actual[a:b])*np.sign(before)<50:
                continue
            reverse=-(actual[c:d]-goal[c:d])*np.sign(before)
            peak=max(0,float(reverse.max()))
            results.append(dict(at=rnd(t[i]),command=rnd(before),opposite=rnd(peak),ratio_pct=rnd(100*peak/abs(before),1)))
        if results:
            out[axis]=dict(count=len(results),median_pct=rnd(np.median([v["ratio_pct"] for v in results]),1),
                           worst=max(results,key=lambda v:v["opposite"]))
    return out


class Batches:
    """Decode contiguous ArduPilot ISBH/ISBD gyro blocks. No cross-gap concatenation."""
    def __init__(self):
        self.active=None
        self.bands=defaultdict(list)
        self.invalid=0
        self.instances=set()
        self.curves=defaultdict(lambda:np.zeros(119))

    def consume(self,m):
        if m.get_type()=="IMU":
            self.instances.add(int(getattr(m,"I",0)))
            return
        if m.get_type()=="ISBH":
            self.invalid+=int(self.active is not None)
            self.active=None
            if m.type==1 and 128<=m.smp_cnt<=32768 and 60<m.smp_rate<100000 and m.mul>0:
                self.active=(m,[])
            return
        if self.active is None:
            return
        h,blocks=self.active
        if h.N!=m.N or m.seqno!=len(blocks) or any(len(x)!=32 for x in (m.x,m.y,m.z)):
            self.invalid+=1
            self.active=None
            return
        blocks.append([m.x,m.y,m.z])
        if len(blocks)*32<h.smp_cnt:
            return
        self.active=None
        values=np.degrees(np.concatenate(blocks,axis=1)[:,:h.smp_cnt]/h.mul)
        freq=np.fft.rfftfreq(h.smp_cnt,1/h.smp_rate)
        band=(freq>=10)&(freq<=min(600,h.smp_rate*.45))
        if band.sum()<5:
            return
        for axis,x in zip(AXES,values):
            p=power(x)[band]
            if p.sum()>0:
                self.curves[int(h.instance),axis]+=np.histogram(freq[band],bins=np.arange(10,606,5)[:120],weights=p)[0]
                self.bands[int(h.instance),axis].append([float(freq[band][p.argmax()]),float(np.sqrt(p.sum())),float(h.smp_rate)])

    def finish(self,config):
        opt=config.get("INS_LOG_BAT_OPT")
        count=len(self.instances)
        out=[]
        for (inst,axis),items in sorted(self.bands.items()):
            direction="未知"
            sensor=inst
            if opt is not None:
                bits=int(opt)
                if bits&4 or bits&3==3:
                    if count and self.instances==set(range(count)) and inst<2*count:
                        direction="滤后" if inst>=count else "滤前"
                        sensor=inst%count
                else:
                    direction="滤后" if bits&2 else "滤前"
            peaks,rms,fs=np.array(items).T
            hist,edges=np.histogram(peaks,bins=np.arange(10,606,5),weights=rms**2)
            i=hist.argmax()
            out.append(dict(instance=inst,sensor=sensor,stage=direction,axis=axis,batches=len(items),
                            median_rms=rnd(np.median(rms)),peak_band=f"{edges[i]}–{edges[i+1]}",
                            rate=rnd(np.median(fs),1),curve=[[12.5+5*j,rnd(val,6)] for j,val in
                            enumerate(np.sqrt(self.curves[inst,axis]/len(items))) if 12.5+5*j<=min(fs)*.45]))
        return out


def diagnostics(t,pairs,channels,values,config,high,quiet_data):
    """Peak motion and conditional band energy are hypotheses, never fault labels."""
    from signal_ai import step_response
    out={"step_response":{axis:step_response(t,*pair) for axis,pair in pairs.items()},
         "noise_sources":{},"voltage_sag_v":None,"motor_balance":None}
    thr=values.get("setpoint[3]")
    if thr is None or len(pairs)!=3 or len(t)<500 or thr.min()<0 or thr.max()>1000:
        return out
    dt=float(np.median(np.diff(t)))
    if not 0<dt<=.004:
        return out
    n=round(1/dt)
    f=np.fft.rfftfreq(n,dt)
    motors=[values.get(f"motor[{i}]") for i in range(4)]
    poles=int(config.get("motor_poles","0"))
    speed=[v for k,v in values.items() if k.startswith("eRPM[")]
    if speed and poles>=2 and poles%2==0:
        out["observed_rpm_hz"]={str(i+1):list(map(rnd,np.percentile(x[x>0]*100/60/(poles/2),[10,90])))
                                for i,x in enumerate(speed) if np.any(x>0)}
    drive=np.max([abs(goal) for _,goal in pairs.values()],axis=0)
    voltage=values.get("vbatLatest")
    bias,low,full=[],[],[]
    peaks,bursts=defaultdict(list),defaultdict(list)
    for start in np.arange(.75,t[-1]-1.75,1):
        a,b=np.searchsorted(t,[start,start+1])
        if abs(b-a-n)>.08*n or np.diff(t[a:b]).max()>1.8*dt:
            continue
        sl=slice(a,b)
        level=np.median(thr[sl])
        if voltage is not None and min(voltage[sl])>0:
            if 100<=level<350:
                low.append(np.median(voltage[sl]))
            elif level>=650:
                full.append(np.median(voltage[sl]))
        steady=(100<=level<800 and np.ptp(thr[sl])<=120 and np.percentile(drive[sl],95)<=40
                and not any(x is not None and max(x[sl])>=high for x in motors))
        if steady and all(x is not None for x in motors) and "motor[4]" not in values:
            bias.append([np.mean(x[sl]) for x in motors])
        rpm=[np.median(v[sl])*100/60/(poles/2) for v in speed] if poles>=2 and poles%2==0 else []
        for axis,(gyro,goal) in pairs.items():
            err=gyro[sl]-goal[sl]
            def ps(x):
                return power(np.interp(start+np.arange(n)*dt,t[sl],x))
            if (level<350 and np.ptp(thr[sl])>100) or energy(err)>15 or max(abs(goal[sl]))>150:
                p=ps(err)
                band=(f>=20)&(f<=70)
                total=p[f>=2].sum()
                if total>0:
                    bursts[axis].append(dict(at_s=rnd(start),share_pct=rnd(100*p[band].sum()/total),
                        peak_hz=rnd(f[band][p[band].argmax()]),rms=rnd(np.sqrt(p[band].sum()))))
            if not steady:
                continue
            p=ps(channels.get(axis+"滤前",gyro)[sl])
            for lo,hi in ((15,70),(60,600)):
                band=(f>=lo)&(f<=min(hi,.45/dt))
                k=np.where(band)[0][p[band].argmax()]
                if p[k]<=max(.03,12*np.median(p[k-8:k+9]),.04*p[band].sum()):
                    continue
                match=next((j for j in (1,2,3) if any(abs(f[k]-j*h)<=max(5,.05*f[k]) for h in rpm if h>0)),None)
                peaks[axis,lo].append((int(level//100)*10,float(f[k]),match))
    if bias:
        mean=np.mean(bias,axis=0)
        out["motor_balance"]=dict(seconds=len(bias),means=list(map(rnd,mean)),bias=list(map(rnd,mean-mean.mean())),
                                  span=rnd(np.ptp(mean)),span_pct=rnd(100*np.ptp(mean)/mean.mean()) if mean.mean()>0 else None)
    if low and full:
        out["voltage_sag_v"]=rnd(np.median(low)-np.median(full))
    for axis in pairs:
        q=quiet_data.get(axis,{})
        item=dict(bands=[],propwash_candidate=max(bursts[axis],key=lambda x:x["rms"],default=None))
        if q.get("hf",0)>0:
            if q.get("raw",0)>0:
                item["pre_to_post_attenuation_db"]=rnd(20*np.log10(q["raw"]/q["hf"]))
            if "d" in q:
                item["dterm_noise_ratio"]=rnd(q["d"]/q["hf"])
        for lo in (15,60):
            rows=peaks[axis,lo]
            bins=sorted({r[0] for r in rows})
            if not bins:
                continue
            y=np.array([np.median([v for b,v,_ in rows if b==k]) for k in bins])
            label="证据不足"
            if len(bins)>=2 and np.ptp(y)<=5:
                label="疑似固定共振"
            elif len(bins)>=3 and np.corrcoef(bins,y)[0,1]>.9:
                label="疑似转速谐波" if rpm_available(speed,poles,rows) else "随油门漂移，未确认转速"
            item["bands"].append(dict(label=label,range_hz=[lo,min(70 if lo==15 else 600,rnd(.45/dt))],
                 peaks_by_throttle={str(b):rnd(v) for b,v in zip(bins,y)},
                 rpm_match_pct={str(j):rnd(100*sum(m==j for _,_,m in rows)/len(rows)) for j in (1,2,3)}
                 if speed and poles>=2 and poles%2==0 else None))
        out["noise_sources"][axis]=item
    return out


def rpm_available(speed,poles,rows):
    return bool(speed and poles and any(sum(m==j for _,_,m in rows)>=len(rows)/2 for j in (1,2,3)))
