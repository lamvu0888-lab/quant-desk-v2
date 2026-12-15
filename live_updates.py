"""Keep the last rendered workspace readable while a live fragment updates."""
import streamlit as st


STYLE = """
<style>
/* A timed fragment temporarily marks its previous elements stale while the
   next snapshot is calculated. Keep that snapshot legible. Source ages,
   connection messages and disabled widgets retain their normal behavior. */
:is(.st-key-qd_live_workspace,.st-key-qd_live_paper) [data-stale="true"] {
    opacity: 1 !important;
    animation: none !important;
    transition: none !important;
}
:is(.st-key-qd_live_workspace,.st-key-qd_live_paper) {
    overflow-anchor: none;
}
.st-key-qd_feed_status {
    min-height: 1.5rem;
}
</style>
"""


def install():
    """Install before the fragment so it remains applied during each update."""
    st.markdown(STYLE, unsafe_allow_html=True)
