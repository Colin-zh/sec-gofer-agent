/** API 文档（Swagger UI）。
 *
 * **就是 FastAPI 自带的那份 `/docs`**（nginx 直接反代出来），这里用 iframe 内嵌，
 * 好处是留在应用外壳里（侧栏还在、路由可分享 `/api-docs`）。
 *
 * 注意：swagger-ui 的 js/css 走 jsdelivr CDN —— 完全离线的部署需要改成自托管资源
 * （见 `apps/web/nginx.conf` 里 `/docs` 那段的注释）。
 */

import { BackToChatButton } from "../components/BackToChatButton";
import { Icon } from "../components/Icon";

export function ApiDocsPage() {
  return (
    <div className="apidocs-page">
      <header className="apidocs-head">
        <span className="apidocs-icon">
          <Icon name="help" size={20} />
        </span>
        <div>
          <h1>API 文档</h1>
          <p>
            server 的 OpenAPI（<code>/openapi.json</code>）· 由 FastAPI 自动生成
          </p>
        </div>
        <span className="spacer" />
        <a className="apidocs-open" href="/docs" target="_blank" rel="noreferrer">
          新窗口打开
        </a>
        <BackToChatButton />
      </header>
      <iframe className="apidocs-frame" src="/docs" title="API 文档" />
    </div>
  );
}
