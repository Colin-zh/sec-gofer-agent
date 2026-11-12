/** 快捷指令（静态清单，来自 `GET /api/commands`）。 */

import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { CommandOut } from "../api/types";
import { Panel } from "../components/Panel";

export function CommandsPage() {
  const [items, setItems] = useState<CommandOut[]>([]);

  useEffect(() => {
    void api.listCommands().then((r) => setItems(r.items));
  }, []);

  return (
    <Panel
      title="快捷指令"
      icon="instructions"
      subtitle="斜杠命令与等价的界面操作"
    >
      <table className="panel-table">
        <thead>
          <tr>
            <th>命令</th>
            <th>名称</th>
            <th>说明</th>
            <th>界面等价</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.name}>
              <td>
                <code>{item.name}</code>
              </td>
              <td>{item.title}</td>
              <td className="wrap">{item.description}</td>
              <td>
                <code>{item.shortcut || "—"}</code>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}
