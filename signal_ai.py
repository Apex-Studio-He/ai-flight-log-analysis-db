"""Within-recording isolation forest and signal measurements. No remote inference."""
import math
import numpy as np

AXES = ("横滚", "俯仰", "偏航")


def rnd(x, digits=3):
    return round(float(x), digits)


def isolation_scores(x, trees=64):
    """Liu et al., Isolation Forest (2008). Exact harmonic correction, fixed seed."""
    n = len(x)
    size = min(128, n)
    if size < 16 or not np.isfinite(x).all() or not np.any(np.ptp(x, axis=0)):
        return None
    limit = math.ceil(math.log2(size))
    correction = [0., 0.] + [2 * sum(1/i for i in range(2, k+1)) for k in range(2, size+1)]
    rng = np.random.default_rng(2026)
    lengths = np.zeros(n)

    def visit(train, test, depth):
        if not len(test):
            return
        if len(train) > 1 and depth < limit:
            values = x[train]
            low, high = values.min(0), values.max(0)
            candidates = np.flatnonzero(high > low)
            if len(candidates):
                j = rng.choice(candidates)
                threshold = rng.uniform(low[j], high[j])
                train_left = values[:, j] < threshold
                test_left = x[test, j] < threshold
                visit(train[train_left], test[test_left], depth+1)
                visit(train[~train_left], test[~test_left], depth+1)
                return
        lengths[test] += depth + correction[len(train)]

    for _ in range(trees):
        visit(rng.choice(n, size, replace=False), np.arange(n), 0)
    return np.exp2(-lengths / (trees * correction[size]))


def spectrum(t, x, step, low=False):
    """Welch estimate. Resample inside contiguous stretches, never bridge long gaps."""
    rate = 1 / step
    if rate < 160 or len(x) < rate * 0.45:
        return None
    length = round(rate * 0.4)
    taper = np.hanning(length)
    freq = np.fft.rfftfreq(length, step)
    band = (freq >= 10) & (freq < 60) if low else (freq >= 60) & (freq <= min(600, 0.45*rate))
    if band.sum() < 4:
        return None
    power = np.zeros(len(freq))
    count = 0
    for block in np.split(np.arange(len(t)), np.flatnonzero(np.diff(t) > 1.8*step)+1):
        if len(block) < length:
            continue
        grid = np.arange(t[block[0]], t[block[-1]], step)
        signal = np.interp(grid, t[block], x[block])
        for i in range(0, len(signal)-length+1, length//2):
            v = signal[i:i+length]
            power += abs(np.fft.rfft((v-v.mean())*taper))**2
            count += 1
    if not count or not power[band].any():
        return None
    power *= 2 / (count * length * (taper**2).sum())
    return {"peak_hz": rnd(freq[band][power[band].argmax()], 1),
            "band_rms": rnd(np.sqrt(power[band].sum())), "band_hz": [rnd(freq[band][0],1), rnd(freq[band][-1], 1)],
            "windows": count, "curve": [[rnd(h,1),rnd(v,6)] for h,v in zip(freq[band],np.sqrt(power[band]))]}


def examine(t, pairs, channels=None):
    """Pairs consist of measured rate and commanded rate in deg/s."""
    if len(t) < 2 or not np.isfinite(t).all() or np.any(np.diff(t) <= 0):
        raise ValueError("时间轴缺失、重复或倒退，无法建立可靠时间窗。请分段检查。")
    dt = np.diff(t)
    step = float(np.median(dt))
    if not 1e-6 <= step <= 5:
        raise ValueError("采样间隔不合理，请核对时间单位")
    # A frame clock can alternate 495/505 us. Use mean of non-gap intervals.
    step = float(np.mean(dt[dt <= 1.8*step]))
    length = max(0.1, round(8*step, 3))
    if t[-1]-t[0] > 86400:
        raise ValueError("时间跨度过大，先按飞行段拆分")
    out = dict(samples=len(t), rate_hz=rnd(1/step,1), gaps=int((dt > 1.8*step).sum()),
               max_interval_s=rnd(dt.max(),6), tracking={}, spectra={}, windows=[], window_s=length)
    features = []
    for axis, (actual, target) in pairs.items():
        if not np.isfinite([actual, target]).all() or max(abs(actual).max(),abs(target).max()) > 20000:
            raise ValueError("角速度有非法值或量纲可疑，已停止分析")
        err = actual-target
        k = abs(err).argmax()
        out["tracking"][axis] = dict(rms=rnd(np.mean(err**2)**.5),
                                    p95=rnd(np.percentile(abs(err),95)), peak=rnd(abs(err[k])),
                                    at=rnd(t[k],4), actual=rnd(actual[k]), target=rnd(target[k]))
        features.extend([(axis+"误差",err), (axis+"指令",target),
                         (axis+"变化",np.r_[0,np.diff(actual)])])
        if channels is not None:
            residual = spectrum(t,err,step,low=True)
            if residual:
                out["spectra"][axis+"误差"] = residual
            for label, values in (("滤后",actual), ("滤前",channels.get(axis+"滤前")),
                                  ("D项",channels.get(axis+"D项"))):
                if values is not None:
                    spec = spectrum(t,values,step)
                    if spec:
                        out["spectra"][axis+label] = spec
    if not features:
        return out
    if channels is not None:
        features.extend((name,x) for name,x in channels.items() if not name.endswith("滤前"))
    starts = np.arange(t[0], t[-1], length)
    bounds = np.searchsorted(t, np.r_[starts,starts[-1]+length])
    windows, feats = [], []
    cuts = np.flatnonzero(dt > 1.8*step)
    for a,b in zip(bounds[:-1],bounds[1:]):
        if b-a < max(4,0.70*length/step) or np.searchsorted(cuts,b-1) != np.searchsorted(cuts,a):
            continue
        row = [np.sqrt(np.mean(x[a:b]**2)) for _,x in features]
        if not np.isfinite(row).all():
            continue
        feats.append(row)
        windows.append([rnd(t[a],4),rnd(t[b-1],4)])
    out["valid_windows"] = len(windows)
    if len(windows)<16:
        return out
    matrix = np.asarray(feats)
    scores = isolation_scores(matrix)
    if scores is None:
        return out
    median = np.median(matrix, axis=0)
    scale = np.maximum(np.percentile(matrix,75,axis=0)-np.percentile(matrix,25,axis=0),1.)
    for i in np.argsort(-scores):
        start,end = windows[i]
        if any(abs(w["start"]-start)<length*2 for w in out["windows"]):
            continue
        j = int(np.argmax(abs(matrix[i]-median)/scale))
        out["windows"].append(dict(start=start, end=end, score=rnd(scores[i],4),
                                  feature=features[j][0], value=rnd(matrix[i,j]), median=rnd(median[j])))
        if len(out["windows"]) == 3:
            break
    return out


def step_response(t, actual, command, minimum_rate=250):
    """Median event-aligned response to isolated command steps, in gain units."""
    def missing(reason):
        return dict(status="insufficient_excitation",reason=reason)
    if len(t)<2*minimum_rate or t[-1]-t[0]<2:
        return missing("有效记录不足 2 秒")
    dt=float(np.median(np.diff(t)))
    if not 0<dt<=1.01/minimum_rate:
        return missing(f"采样率低于 {minimum_rate} Hz")
    # Compare command values 8 ms apart, then reject ramps and short plateaus.
    n=max(1,round(.008/dt))
    edges=np.flatnonzero(abs(command[n:]-command[:-n])>=60)
    edges=edges[np.r_[True,np.diff(edges)>n]] if len(edges) else edges
    before,after=round(.06/dt),round(.25/dt)
    grid=np.arange(after)*dt
    curves=[]
    anchors=[]
    last=-after
    for i in edges:
        if i-last<after or i<before or i+n+after>=len(t):
            continue
        u,v=command[i-before:i],command[i+n:i+n+after]
        baseline=float(np.median(u))
        delta=float(np.median(v)-baseline)
        if abs(delta)<60 or max(np.ptp(u),np.ptp(v))>abs(delta)*.12:
            continue
        k=i+int(np.argmax(abs(command[i:i+n+1]-baseline)>=abs(delta)/2))
        if np.max(abs(np.diff(t[k-before:k+after+1])-dt))>.35*dt:
            continue
        base=np.median(actual[k-before:k-n])
        if abs(base-baseline)>abs(delta)*.2:
            continue
        y=np.interp(grid,t[k:k+after+1]-t[k],actual[k:k+after+1])
        curves.append((y-base)/delta)
        anchors.append(rnd(t[k]))
        last=k
        if len(curves)>=150:
            break
    if len(curves)<2:
        fit=wiener_step(t,actual,command,dt)
        if not fit:
            return missing("无独立阶跃且连续激励带宽、相干性或分组一致性不足")
        y,anchors,cutoff=fit
        method="wiener"
    else:
        y=np.median(curves,axis=0)
        method,cutoff="isolated_steps",None
    gain=float(np.median(y[grid>=.2]))
    if not .2<gain<2:
        return missing("稳态增益不可信")
    def crossing(level):
        inds=np.flatnonzero(y>=gain*level)
        if not len(inds):
            return None
        j=inds[0]
        return 0. if not j else float(np.interp(level*gain,y[j-1:j+1],grid[j-1:j+1]))*1000
    t10,t90=crossing(.1),crossing(.9)
    outside=np.flatnonzero(abs(y-1)>.05)
    settle=outside[-1]+1 if len(outside) else 0
    return dict(status="estimated",events=len(anchors),method=method,bandwidth_hz=cutoff,at_s=anchors[:8],
                rise_time_ms=rnd(t90-t10,2),response_delay_ms=rnd(t10,2),
                peak_time_ms=rnd(1000*grid[y.argmax()],2),steady_gain=rnd(gain,4),
                overshoot_pct=rnd(100*max(0,y.max()/gain-1),2),
                settling_time_ms=rnd(1000*grid[settle],2) if settle<.88*len(y) else None,
                curve=[[rnd(grid[j]*1000,2),rnd(y[j],4)] for j in np.linspace(0,len(y)-1,min(101,len(y)),dtype=int)])


def wiener_step(t,actual,command,dt):
    """Regularized H1 estimate on non-overlapping, driven, continuous 1 s windows."""
    n=round(1/dt)
    f=np.fft.rfftfreq(n,dt)
    def fft(x):
        return np.fft.rfft((x-np.mean(x))*np.hanning(n))*2/n
    samples=[]
    for a in range(0,len(t)-n,n):
        sl=slice(a,a+n)
        u=command[sl]
        if np.ptp(u)<90 or np.std(u)<20 or np.max(np.abs(np.diff(t[sl])-dt))>.35*dt:
            continue
        samples.append((fft(u),fft(actual[sl]),rnd(t[a])))
    if len(samples)<5:
        return None
    def estimate(seq):
        x,y=[np.array([row[j] for row in seq]) for j in (0,1)]
        xx=np.mean(abs(x)**2,axis=0)
        yy=np.mean(abs(y)**2,axis=0)
        yx=np.mean(y*x.conjugate(),axis=0)
        coherence=abs(yx)**2/(xx*yy+1e-12)
        usable=(coherence>.6)&(xx>.015)&(f>0)&(f<min(120,.42/dt))
        if np.count_nonzero(usable&(f<15))<9 or np.count_nonzero(usable&(f>=25))<10:
            return None
        cutoff=min(100,float(np.percentile(f[usable],90)))
        if cutoff<35:
            return None
        h=yx/(xx+.005)
        gain=np.median(h[1:5].real)
        if not .6<gain<1.4:
            return None
        # Interpolate only coherent bins and taper the upper band to limit ringing.
        h=np.interp(f,f[usable],h[usable])
        h[0]=gain
        h*=.5+.5*np.cos(np.pi*np.clip((f/cutoff-.7)/.3,0,1))
        pre=round(.05/dt)
        z=np.cumsum(np.roll(np.fft.irfft(h,n),pre))[pre:pre+round(.25/dt)]
        if np.max(abs(z[-round(.05/dt):]-gain))>.12:
            return None
        return z,cutoff
    all_data=estimate(samples)
    if all_data is None:
        return None
    z,cutoff=all_data
    halves=[estimate(samples[i::2]) for i in range(2)]
    if any(v is None or np.sqrt(np.mean((v[0]-z)**2))>.12 for v in halves):
        return None
    return z,[s[2] for s in samples],rnd(cutoff)
