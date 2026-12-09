# PaperPilot Workbench

Run these commands from this directory with Node.js 22.12 or later.

~~~sh
npm ci
npm run dev
~~~

Open http://127.0.0.1:3000 with the FastAPI backend listening on port 8000.
For a production build, run `npm run build` followed by `npm start`.

Set `NEXT_PUBLIC_PAPERPILOT_API_BASE` before building to change the API
address. Set `PAPERPILOT_UI_ORIGINS` on the backend when using a different
frontend port. It accepts a comma-separated list of complete origins.

~~~sh
npm run lint
npm test
npm run build
~~~
