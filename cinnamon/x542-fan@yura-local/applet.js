const Applet = imports.ui.applet;
const Popup = imports.ui.popupMenu;
const GLib = imports.gi.GLib;
const Gio = imports.gi.Gio;
const Mainloop = imports.mainloop;
const ByteArray = imports.byteArray;

function read(path) {
    return ByteArray.toString(GLib.file_get_contents(path)[1]).trim();
}

function sensor(driver, input) {
    const root = '/sys/class/hwmon';
    const dir = GLib.Dir.open(root, 0);
    try {
        for (let name = dir.read_name(); name; name = dir.read_name()) {
            const path = root + '/' + name;
            try {
                if (read(path + '/name') !== driver) continue;
                const text = read(path + '/' + input);
                if (/^\d+$/.test(text)) return Number(text);
            } catch (_) {} // Sensors may disappear during sleep.
        }
    } finally { dir.close(); }
    return null;
}

class SensorApplet extends Applet.TextIconApplet {
    constructor(metadata, orientation, height, id) {
        super(orientation, height, id);
        this.fan = metadata.uuid.startsWith('x542-fan');
        this.unit = this.fan ? ' об/мин' : ' °C';
        this.title = metadata.name;
        this.set_applet_icon_symbolic_name(metadata.icon);
        this.set_applet_label('—');
        this.file = GLib.get_user_config_dir() + '/' + metadata.uuid + '.json';
        this.options = {period: 3, format: 0, warn: this.fan ? 2500 : 65};
        let saved = {};
        try { saved = JSON.parse(read(this.file)) || {}; } catch (_) {}
        this.menuManager = new Popup.PopupMenuManager(this);
        this.menu = new Applet.AppletPopupMenu(this, orientation);
        this.menuManager.addMenu(this.menu);
        const add = item => { this.menu.addMenuItem(item); return item; };
        const row = () => add(new Popup.PopupMenuItem('', {reactive:false}));
        this.nowRow = row();
        this.nowRow.label.set_style('font-size: 1.15em; font-weight: bold;');
        this.detailRow = this.fan ? add(new Popup.PopupSubMenuMenuItem('Режим охлаждения')) : row();
        if (this.fan) {
            this.modes = {silent:'Silent', balanced:'Medium', high:'High'};
            this.buttons = {};
            const labels = {silent:'Тихий', balanced:'Средний', high:'Усиленный'};
            for (const [mode,name] of Object.entries(this.modes)) {
                const button = new Popup.PopupMenuItem(name+'   ·   '+labels[mode]);
                button.connect('activate',()=>this._switchMode(mode));
                this.detailRow.menu.addMenuItem(button);
                this.buttons[mode] = button;
            }
        }
        if (this.fan) {
            this.options.minutes = 15;
            const box = add(new Popup.PopupBaseMenuItem({reactive:false}));
            this.chart = new imports.gi.St.DrawingArea({width:356, height:218});
            box.addActor(this.chart, {span:-1,expand:true});
            this.chart.connect('repaint', area=>this._plot(area));
            this.menu.connect('open-state-changed',(_,open)=>{ if (open) this.chart.queue_repaint(); });
        }
        this.rangeRow = row();
        this.avgRow = row();
        add(new Popup.PopupSeparatorMenuItem());
        const choice = (key, title, values, format) => {
            if (values.includes(saved[key])) this.options[key] = saved[key];
            const sub = add(new Popup.PopupSubMenuMenuItem(title));
            const items = values.map(value => {
                const item = new Popup.PopupMenuItem(format(value));
                sub.menu.addMenuItem(item);
                item.connect('activate', () => {
                    this.options[key] = value;
                    update();
                    this._render();
                    if (key === 'period') this._schedule();
                    try { GLib.file_set_contents(this.file, JSON.stringify(this.options)); }
                    catch (e) { global.logError(e); }
                });
                return item;
            });
            const update = () => {
                sub.label.text = title + '  ·  ' + format(this.options[key]);
                items.forEach((item,i) => item.setShowDot(values[i] === this.options[key]));
            };
            update();
            return items;
        };
        if (this.fan) this.windows = choice('minutes','График за',[5,15,30,60],v=>v+' мин');
        this.formats = choice('format','На панели',[0,1,2],v=>['С единицами','Только число','Только значок'][v]);
        this.periods = choice('period','Обновление',[1,3,5,10,30],v=>v+' с');
        this.limits = choice('warn','Подсветка от',this.fan ? [0,1500,2000,2500,3000,3500] : [0,50,55,60,65,70,75,80],
            v=>v ? v+this.unit : 'Выкл.');
        add(new Popup.PopupSeparatorMenuItem());
        const reset = add(new Popup.PopupMenuItem('Сбросить статистику'));
        reset.connect('activate',()=>{ this._reset(); this._render(); this._refresh(); });
        this.live = true;
        this._reset();
        this._render();
        this._refresh();
        this._schedule();
    }

    _record(rpm, fallback) {
        const now = Date.now();
        const cpu = fallback ? null : sensor('coretemp','temp1_input');
        this.latest = null;
        if (cpu !== null && rpm !== null && cpu > 0 && cpu < 130000) {
            this.latest = {time:now, temp:Math.round(cpu/1000), rpm};
            this.points.push(this.latest);
        }
        while (this.points.length && (this.points[0].time < now-3600000 || this.points.length > 3601))
            this.points.shift();
    }

    _plot(area) {
        const cr = area.get_context();
        try {
            const [w,h] = area.get_surface_size();
            if (!(w>0 && h>0)) return;
            cr.scale(w/356,h/218);
            const cutoff = Date.now()-this.options.minutes*60000;
            const data = this.points.filter(p=>p.time>=cutoff);
            const last = this.latest && this.latest.time>=cutoff ? this.latest : null;
            const temps = data.map(p=>p.temp), speeds = data.map(p=>p.rpm);
            const low = Math.floor((Math.min(42,...temps)-2)/5)*5;
            const dx = Math.max(3,Math.ceil((Math.max(45,...temps)+2-low)/5));
            const base = Math.max(0,Math.floor((Math.min(1050,...speeds)-40)/100)*100);
            const dy = Math.max(50,Math.ceil((Math.max(1100,...speeds)+40-base)/200)*50);
            const x = t=>46+(t-low)*58/dx;
            const y = r=>163-(r-base)*30/dy;
            cr.selectFontFace('Sans',0,0);
            const text = (s,x,y,size,color,align=0) => {
                cr.setSourceRGB(...color);
                cr.setFontSize(size);
                cr.moveTo(x-align*cr.textExtents(String(s)).xAdvance,y);
                cr.showText(String(s));
            };
            const muted=[.68,.74,.82], ice=[.36,.84,.93], gold=[1,.72,.32];
            cr.setSourceRGB(.08,.11,.16);
            cr.paint();
            text('Обороты, об/мин',12,20,13,muted);
            text(last ? last.temp+' °C   ·   '+last.rpm+' об/мин' : 'Нет свежих данных',345,20,13,gold,1);
            cr.setLineWidth(1);
            for (let i=0;i<=5;i++) {
                const px=46+i*58;
                cr.moveTo(px+.5,43); cr.lineTo(px+.5,163);
            }
            for (let i=0;i<=4;i++) {
                const py=163-30*i;
                cr.moveTo(46,py+.5); cr.lineTo(336,py+.5);
            }
            cr.setSourceRGB(.19,.24,.31); cr.stroke();
            for (let i=0;i<=5;i++) text(low+i*dx,46+58*i,181,11,muted,.5);
            for (let i=0;i<=4;i++) text(base+i*dy,39,167-30*i,11,muted,1);
            text('Температура процессора, °C',191,198,12,muted,.5);
            const bins = new Map();
            for (const p of data) {
                const b = bins.get(p.temp) || {sum:0,n:0};
                b.sum+=p.rpm; b.n++; bins.set(p.temp,b);
                cr.setSourceRGBA(...ice,.38);
                cr.arc(x(p.temp),y(p.rpm),2.3,0,Math.PI*2); cr.fill();
            }
            let prev;
            cr.setLineWidth(1.6); cr.setSourceRGB(...ice);
            for (const [t,b] of [...bins].sort((a,b)=>a[0]-b[0])) {
                const px=x(t), py=y(b.sum/b.n);
                if (prev && t-prev.t<=2) {
                    cr.moveTo(prev.px,prev.py); cr.lineTo(px,py); cr.stroke();
                }
                cr.arc(px,py,2.7,0,Math.PI*2); cr.fill();
                prev={t,px,py};
            }
            if (last) {
                cr.setSourceRGB(...gold);
                cr.arc(x(last.temp),y(last.rpm),5,0,Math.PI*2); cr.fill();
            }
            text('Среднее по температуре',12,212,11,ice);
            text('Текущий замер',344,212,11,gold,1);
            this.plotted = data.length;
        } finally { cr.$dispose(); }
    }

    _schedule() {
        if (this.timer) Mainloop.source_remove(this.timer);
        this.timer = Mainloop.timeout_add_seconds(this.options.period, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _reset() {
        this.points = [];
        this.latest = null;
        this.min = Infinity;
        this.max = -Infinity;
        this.sum = this.count = 0;
        this.since = GLib.DateTime.new_now_local().format('%H:%M');
    }

    _sample(value, detail, fallback=false) {
        if (!this.live) return;
        if (this.fan) this._record(value, fallback);
        this.value = value;
        this.detail = detail;
        this.fallback = fallback;
        if (value !== null && !fallback) {
            this.min = Math.min(this.min,value);
            this.max = Math.max(this.max,value);
            this.sum += value;
            this.count++;
        }
        this._render();
    }

    _render() {
        if (this.chart && this.menu.isOpen) this.chart.queue_repaint();
        const {format,warn} = this.options;
        const valid = this.value != null;
        const num = valid ? (this.fallback ? '~' : '') + this.value : '—';
        const full = valid ? num + this.unit : num;
        const hot = valid && warn > 0 && this.value >= warn;
        this.set_applet_label([full,num,''][format]);
        const color = hot ? 'color: #ffad52;' : '';
        this._applet_label.set_style(color);
        this._applet_icon.set_style(color);
        this.nowRow.label.text = this.title + '   ' + full;
        this.detailRow.label.text = this.pending ? 'Включаю '+this.modes[this.pending]+'…' : (this.detail || 'Ожидание данных…');
        if (this.fan) {
            for (const [name,button] of Object.entries(this.buttons)) {
                button.setShowDot(name === this.mode);
                button.setSensitive(!!this.mode && !this.pending);
            }
        }
        this.rangeRow.label.text = this.count ? 'Мин. ' + this.min + '    Макс. ' + this.max + this.unit : 'Нет точных замеров';
        this.avgRow.label.text = 'Среднее с ' + this.since + '    ' + (this.count ? Math.round(this.sum/this.count) + this.unit : '—');
        this.set_applet_tooltip(this.nowRow.label.text + '\n' + this.detailRow.label.text);
    }

    _switchMode(mode) {
        if (this.pending || !Object.hasOwnProperty.call(this.modes,mode) || this.mode === mode) return;
        this.pending = mode;
        this._render();
        const finish = ok => {
            if (!this.live) return;
            this.pending = null;
            if (!ok) imports.ui.main.notifyError('Режим не подтверждён','Проверьте состояние службы командой x542-fan status');
            this._render();
            this._refresh();
        };
        try {
            const proc = Gio.Subprocess.new(['/usr/bin/sudo','-n','/usr/local/bin/x542-fan','--live',mode],
                Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
            proc.wait_check_async(null,(child,res)=>{
                let ok = false;
                try { ok = child.wait_check_finish(res); } catch (_) {}
                finish(ok);
            });
        } catch (_) { finish(false); }
    }

    _refresh() {
        if (!this.fan) {
            const cpu = sensor('coretemp','temp1_input');
            const cores = [2,3].map(i=>sensor('coretemp','temp'+i+'_input'));
            this._sample(cpu === null ? null : Math.round(cpu/1000),
                cores.includes(null) ? 'Intel coretemp' : cores.map((t,i)=>'Ядро '+(i+1)+'   '+Math.round(t/1000)+' °C').join('     '));
            return;
        }
        if (this.busy) return;
        this.busy = true;
        const fallback = () => {
            this.busy = false;
            this.mode = null;
            if (this.live) this._sample(sensor('asus','fan1_input'),'ASUS hwmon · данные могут устареть',true);
        };
        const get = (iface,key,done) => {
            Gio.DBus.system.call('org.freedesktop.systemd1','/org/freedesktop/systemd1/unit/x542_2dfan_2eservice',
                'org.freedesktop.DBus.Properties','Get',new GLib.Variant('(ss)',['org.freedesktop.systemd1.'+iface,key]),
                null,Gio.DBusCallFlags.NONE,1500,null,(bus,result)=>{
                    let value;
                    try { value = bus.call_finish(result).deep_unpack()[0].deep_unpack(); }
                    catch (_) { fallback(); return; }
                    if (this.live) done(value);
                });
        };
        get('Unit','ActiveState',state=>{
            if (state !== 'active') return fallback();
            get('Service','StatusText',text=>{
                const m = text.match(/^(silent|balanced|high):\s*(\d+) rpm/);
                if (!m) return fallback();
                this.busy = false;
                if (this.lastProfile && this.lastProfile !== m[1]) this._reset();
                this.lastProfile = this.mode = m[1];
                this._sample(Number(m[2]),'Режим охлаждения   ·   '+this.modes[this.mode]);
            });
        });
    }

    on_applet_clicked() { this.menu.toggle(); }

    on_applet_removed_from_panel() {
        this.live = false;
        if (this.timer) Mainloop.source_remove(this.timer);
        this.menu.destroy();
    }
}

function main(metadata,orientation,height,id) {
    return new SensorApplet(metadata,orientation,height,id);
}
