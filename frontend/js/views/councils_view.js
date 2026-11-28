window.VSCouncils = {
  data() {
    return { rows: [], locks: [], err: "", msg: "", form: { code: "", title: "", chain_id: 1, quorum_bps: 4000, pass_bps: 5000, timelock_secs: 86400, note: "" } };
  },
  async mounted() { await this.load(); },
  methods: {
    mutexKey(id) { return `freeze:council:${id}`; },
    mutexHolder(id) {
      const hit = this.locks.find((l) => l.resource_key === this.mutexKey(id));
      return hit ? hit.holder : "";
    },
    async load() {
      try {
        const [rows, locks] = await Promise.all([VSApi.councils(), VSApi.locks()]);
        this.rows = rows; this.locks = locks; this.err="";
      } catch(e){ this.err=e.message; }
    },
    async create() {
      try { await VSApi.createCouncil(this.form); this.msg="已创建"; await this.load(); }
      catch(e){ this.err=e.message; }
    },
    async freeze(id){ try{ await VSApi.freezeCouncil(id); await this.load(); } catch(e){ this.err=e.message; } },
    async activate(id){ try{ await VSApi.activateCouncil(id); await this.load(); } catch(e){ this.err=e.message; } },
  },
  template: `
  <div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="msg ok" v-if="msg">{{ msg }}</div>
    <div class="panel">
      <h2>新建议事会</h2>
      <div class="form-row">
        <div class="field"><label>代码</label><input v-model="form.code" /></div>
        <div class="field"><label>标题</label><input v-model="form.title" /></div>
        <div class="field"><label>链 ID</label><input type="number" v-model.number="form.chain_id" /></div>
        <div class="field"><label>法定人数 bps</label><input type="number" v-model.number="form.quorum_bps" /></div>
        <div class="field"><label>通过线 bps</label><input type="number" v-model.number="form.pass_bps" /></div>
        <div class="field"><label>时锁秒</label><input type="number" v-model.number="form.timelock_secs" /></div>
      </div>
      <button class="btn" @click="create">创建</button>
    </div>
    <div class="panel">
      <h2>议事会列表</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>代码</th><th>标题</th><th>链</th><th>法定/通过</th><th>时锁</th><th>状态 / 冻结议事会互斥</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="r in rows" :key="r.id">
              <td>{{ r.code }}</td><td>{{ r.title }}</td><td>{{ r.chain_id }}</td>
              <td>{{ r.quorum_bps }}/{{ r.pass_bps }}</td><td>{{ r.timelock_secs }}s</td>
              <td>
                <span class="tag" :class="r.status==='active'?'ok':(r.status==='frozen'?'warn':'')">{{ r.status }}</span>
                <div v-if="r.status==='frozen'" style="margin-top:0.25rem">
                  <span class="tag warn">{{ mutexKey(r.id) }}</span>
                  <span class="tag">持键 {{ mutexHolder(r.id) || '—' }}</span>
                </div>
              </td>
              <td>
                <button class="btn ghost" v-if="r.status==='active'" @click="freeze(r.id)">冻结</button>
                <button class="btn ghost" v-else @click="activate(r.id)">激活</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>`
};
