// The lab page's build: one bundle into dist/, which the image copies to
// /opt/gc-agent-web/static (deployment/Dockerfile). Nothing is loaded from
// the internet at run time: KaTeX's fonts are bundled with the page.
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
	plugins: [react()],
	build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 2000 },
});
