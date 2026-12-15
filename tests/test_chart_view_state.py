"""Chart data changes retain the user's view in one persistent browser component."""
import json
from pathlib import Path
import shutil
import subprocess

import plotly.graph_objects as go
import pytest

import stable_plot
from terminal_style import plot


@pytest.fixture
def rendered(monkeypatch):
    state = {"desk_ticker": "SPY", "desk_mode": "Live", "_qd_chart_scope": ("SPY", "2026-12-15", "0 DTE")}
    calls = []
    monkeypatch.setattr(stable_plot.st, "session_state", state)
    monkeypatch.setattr(stable_plot, "_renderer", lambda _: (lambda **args: calls.append(args), None))
    return state, calls


def figure(values=(1, 2), revision=None):
    fig = go.Figure(go.Scatter(x=[1, 2], y=list(values), name="Price"))
    fig.update_layout(height=330, uirevision=revision)
    return fig


def test_updated_data_keeps_component_and_view_revision(rendered):
    state, calls = rendered
    plot(figure(), "price_test")
    state["last_quote_time"] = "2026-12-15T15:02:04Z"
    plot(figure((2, 5)), "price_test")
    initial, updated = calls
    assert initial["key"] == updated["key"] == "price_test"
    assert initial["spec"]["layout"]["uirevision"] == updated["spec"]["layout"]["uirevision"]
    assert initial["spec"]["data"] != updated["spec"]["data"]
    assert updated["height"] == 330 and updated["config"]["displayModeBar"] is False


@pytest.mark.parametrize("change", [
    {"_qd_chart_scope": ("QQQ", "2026-12-15", "0 DTE")},
    {"_qd_chart_scope": ("SPY", "2026-12-16", "0 DTE")},
    {"movement_plot_interval": 3},
])
def test_changed_symbol_session_or_timeframe_resets_view(rendered, change):
    state, calls = rendered
    plot(figure(), "price_test")
    state.update(change)
    plot(figure(), "price_test")
    assert calls[0]["key"] == calls[1]["key"]
    assert calls[0]["spec"]["layout"]["uirevision"] != calls[1]["spec"]["layout"]["uirevision"]


def test_explicit_chart_revision_and_contract_scope_are_honored(rendered):
    _, calls = rendered
    for revision, contract in [("native", "SPY-call"), ("native", "SPY-call"), ("other", "SPY-call"), ("other", "SPY-put")]:
        stable_plot.render_plot(figure(revision=revision), "option", scope=(contract,"2026-12-15"),
                                config={"scrollZoom": True}, alt="Option projection")
    revisions = [c["spec"]["layout"]["uirevision"] for c in calls]
    assert revisions[0] == revisions[1] and revisions[1] != revisions[2] != revisions[3]
    assert calls[0]["label"] == "Option projection" and calls[0]["config"]["scrollZoom"] is True


def test_automatic_sweep_bounds_change_without_resetting_view():
    from datetime import datetime, timezone
    from contract_sweep import price_figure
    from v3_options import contract_spec
    at = datetime(2026, 12, 15, 16, tzinfo=timezone.utc)
    row = {"contract":"SPY261215C00700000", "symbol":"SPY", "expiry":"2026-12-15",
           "type":"call", "strike":700, "multiplier":100, "standard":True}
    spec = contract_spec(row,"SPY")
    args=(spec,[690.,700.,710.],700.,705.,at,.25,.04,0.,2.,1,.65,.05)
    first=price_figure(*args)
    updated=price_figure(spec,[691.,701.,711.],701.,705.,at,.25,.04,0.,2.,1,.65,.05)
    assert first.layout.uirevision == updated.layout.uirevision
    assert first.layout.xaxis.range != updated.layout.xaxis.range


HARNESS = r"""
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const handlers={}, messages=[], calls=[], nodes={};
for(const id of ['surface','chart','error'])nodes[id]={style:{},clientWidth:700,hidden:true,
  attrs:{},setAttribute(k,v){this.attrs[k]=v;}};
nodes.chart.on=(k,fn)=>handlers[k]=fn;
nodes.chart._fullLayout={xaxis:{range:[2,4]},yaxis:{range:[10,20]}};
const listeners={},parent={postMessage(x){messages.push(x)}};
let resize, deferred=false,release;
const context={console,structuredClone,Map,JSON,parent,document:{body:{style:{}},getElementById:id=>nodes[id]},
  window:{addEventListener:(k,fn)=>listeners[k]=fn},
  ResizeObserver:class{constructor(fn){resize=fn;}observe(){}},
  Plotly:{async react(node,data,layout,config){calls.push({node,data,layout,config});node.data=data;
    if(deferred){deferred=false;await new Promise(resolve=>release=resolve);}}}};
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function send(value,revision='same'){
 listeners.message({source:parent,data:{type:'streamlit:render',args:{height:330,label:'Price',
  config:{scrollZoom:true},spec:{data:[{type:'scatter',name:'Price',x:[1,2],y:[value,value+1]}],
    layout:{uirevision:revision,xaxis:{range:[0,20]},yaxis:{autorange:true}}}}}});
}
(async()=>{
 send(1);await tick();assert.equal(calls.length,1);
 handlers.plotly_relayout({'xaxis.range[0]':2,'xaxis.range[1]':4});
 handlers.plotly_restyle([{visible:['legendonly']},[0]]);
 send(3);await tick();assert.equal(calls.length,2);
 assert.deepEqual(Array.from(calls[1].layout.xaxis.range),[2,4]);
 assert.equal(calls[1].data[0].visible,'legendonly');assert.equal(calls[1].data[0].y[0],3);
 assert.equal(calls[0].node,calls[1].node);
 send(3);await tick();assert.equal(calls.length,2);
 nodes.surface.clientWidth=500;resize();await tick();
 assert.equal(calls.at(-1).layout.width,500);assert.deepEqual(Array.from(calls.at(-1).layout.xaxis.range),[2,4]);
 send(4,'new-session');await tick();
 assert.deepEqual(Array.from(calls.at(-1).layout.xaxis.range),[0,20]);
 assert.equal(calls.at(-1).data[0].visible,undefined);
 assert.equal(nodes.surface.attrs['aria-label'],'Price');
 assert.equal(messages.filter(m=>m.type==='streamlit:setFrameHeight').length,1);
 deferred=true;send(5);send(6);send(7);release();await tick();await tick();
 assert.equal(calls.at(-1).data[0].y[0],7);
 assert.equal(calls.at(-2).data[0].y[0],5);
 assert.equal(messages.some(m=>m.type==='streamlit:setComponentValue'),false);
 console.log('Persistent chart retained zoom and legend, applied live values, coalesced updates and resized.');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""


def test_browser_renderer_retains_user_view_and_coalesces_updates():
    if not shutil.which("node"):
        pytest.skip("Node is required to exercise the display renderer")
    script = Path(stable_plot.__file__).with_name("stable_plot") / "plot.js"
    result = subprocess.run(["node","-e",HARNESS,str(script)],text=True,capture_output=True,timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
