"""Display navigation only."""
from datetime import datetime
import streamlit as st
from market_session import ET, session_state

def render(active,go):
    st.markdown("""<style>
    .st-key-terminal_nav{flex-wrap:nowrap!important;overflow-x:auto;align-items:center;gap:4px!important;background:#06101d;border-bottom:1px solid #213c59;padding:4px 6px}
    .st-key-terminal_nav > *{flex-shrink:0!important}
    .st-key-terminal_nav [data-testid=stHorizontalBlock]{gap:4px;align-items:center;flex-wrap:nowrap;overflow-x:auto}
    .st-key-terminal_nav :is(button,a){white-space:nowrap!important;min-height:34px;background:transparent;color:#cbd8ea;border-color:transparent;padding:3px 9px}
    .st-key-terminal_nav :is(button,a) p{font-size:13px;white-space:nowrap}
    .st-key-terminal_nav button[kind=primary],.st-key-terminal_nav button:hover{background:#0e2946;color:#eff8ff;border-color:#3989dd}
    .st-key-terminal_nav button[kind=primary] p{color:#bfe3ff!important}.qd-overview h1{font-size:18px!important}.qd-nameplate{font:bold 19px Arial;white-space:nowrap;color:#f3f7ff;padding-right:10px}
    .st-key-terminal_nav > :has(.qd-time){margin-left:auto}
    .qd-nameplate b{color:#3895ff}.qd-time{font:12px/1.4 Arial;color:#9fb6cf;text-align:right;white-space:nowrap}
    .stApp:has(.qd-overview) .block-container{max-width:1920px;padding-inline:12px}
    .stApp:has(.qd-overview){background:#040c16}
    .stApp:has(.qd-overview) .st-key-qd_feed_status{display:none}
    .stApp:has(.qd-overview) [data-testid=stMainBlockContainer]>div{gap:6px}
    </style>""",unsafe_allow_html=True)
    mode="Preview" if st.session_state.get("desk_mode")=="Preview" else "Paused" if st.session_state.get("desk_paused") else "Live workspace"
    now=datetime.now(ET)
    with st.container(key="terminal_nav",horizontal=True,vertical_alignment="center"):
        st.markdown('<div class="qd-nameplate"><b>▂▅█</b> Quant Desk</div>',unsafe_allow_html=True)
        for label,page in [('Overview','Overview'),('Trade Plan (ABC)','Trade Plan'),
                           ('Options Intelligence','Contracts'),('Movement Intelligence','Movement Detector'),
                           ('Futures Lab','Futures Trading Lab'),('Paper Trading',None),('AI Learning','Learning')]:
            if page:
                st.button(label,key='desk_nav_'+page,on_click=go,args=(page,),
                          type='primary' if page==active else 'secondary')
            else:
                st.link_button(label,'https://quant-desk-v2-lxhzdtkhkjjz2zcpitzb65.streamlit.app/')
        with st.popover('Settings'):
            st.caption('Ticker, feed, workspace mode and expiration are in the sidebar.')
            st.button("Data Health",key="nav_health",on_click=go,args=("Data Health",))
            st.button("Research tools",key="nav_research",on_click=go,args=("Labs",))
        st.markdown(f'<div class="qd-time">{session_state(now)["status"]} · {now:%b %d, %Y %H:%M} ET at load<br>{mode} · Paper status unverified</div>',unsafe_allow_html=True)
