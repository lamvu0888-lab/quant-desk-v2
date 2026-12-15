# Live dashboard display

The dashboard keeps its previous display visible while the next snapshot is calculated. Timed updates continue for quotes, charts, plans and paper results. Source timestamps, quote ages, missing-data messages and connection status still identify delayed or unavailable inputs.

The Market Overview and the other Plotly charts use persistent chart frames. A data update changes the existing figure and retains the user's zoom, pan and legend choices. Changing ticker, session, expiration or relevant chart controls starts a new view. Navigation and a new deployment can reload the page.

Open panels and table positions continue to use their existing controls. The paper scanner runs separately from the browser display.
