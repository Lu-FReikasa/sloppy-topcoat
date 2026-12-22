// The GUI map (proto/ui/gui-map.json): every view of the GUI with the buttons, fields and tabs in
// it, as they are named in both languages. It is read from the source: the modules (meta.ts), what
// each one draws (render.tsx and the components below it) and the two catalogues. The hub's
// `topcoat.guide` answers from it, so the assistant names only what exists.
//
//   npm run gui-map               write proto/ui/gui-map.json
//   npm run gui-map -- --check    fail when it is out of date (gui-map.test.mjs checks the same)
//
// How a component is read: its JSX is followed from the page down, through the components of this
// repository, and every control whose name comes from the catalogue is noted. A label handed down
// as a prop is followed too. What cannot be read from the source (a name the hub sends, an icon
// without a label) is left out: the map lists nothing it is not sure of.
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

/** What a native element is to the person. */
const CONTROLS = {
  button: "button",
  a: "link",
  input: "field",
  select: "choice",
  textarea: "field",
  summary: "section",
};
const HEADINGS = new Set(["h1", "h2", "h3", "h4"]);
const LABEL_PROPS = ["label", "title", "heading", "name", "legend"];
const HELP_PROPS = ["hint", "help", "description"];
/** A button that holds a whole row of texts is named by none of them, and neither is a heading. */
const MAX_NAMES = 4;
const MAX_HEADINGS = 2;
/** Components not to enter: the views inside the shells, and a mock only `?mock=akten` shows. */
const NOT_ENTERED = new Set(["ModuleView", "AktenMock"]);

/** The catalogue as `a.b.c` → text. */
function flatten(catalogue, prefix = "", out = new Map()) {
  for (const [k, v] of Object.entries(catalogue)) {
    if (v && typeof v === "object") flatten(v, `${prefix}${k}.`, out);
    else out.set(prefix + k, String(v));
  }
  return out;
}

const uniq = (list) => [...new Set(list)];

/** The value of an expression known from the props a component got (`mode="care"`), or
 *  `{ known: false }`: only literals, comparisons and logic, so a page drawn in one mode does
 *  not list the controls of another. */
function known(n, lits) {
  const no = { known: false };
  const yes = (value) => ({ known: true, value });
  if (ts.isParenthesizedExpression(n) || ts.isAsExpression(n)) return known(n.expression, lits);
  if (ts.isStringLiteralLike(n)) return yes(n.text);
  if (n.kind === ts.SyntaxKind.TrueKeyword) return yes(true);
  if (n.kind === ts.SyntaxKind.FalseKeyword) return yes(false);
  if (ts.isIdentifier(n)) {
    if (n.text === "undefined") return yes(undefined);
    return lits.has(n.text) ? yes(lits.get(n.text)) : no;
  }
  if (ts.isPrefixUnaryExpression(n) && n.operator === ts.SyntaxKind.ExclamationToken) {
    const v = known(n.operand, lits);
    return v.known ? yes(!v.value) : no;
  }
  if (ts.isBinaryExpression(n)) {
    const [a, b, op] = [known(n.left, lits), known(n.right, lits), n.operatorToken.kind];
    const K = ts.SyntaxKind;
    if (op === K.EqualsEqualsEqualsToken) return a.known && b.known ? yes(a.value === b.value) : no;
    if (op === K.ExclamationEqualsEqualsToken) return a.known && b.known ? yes(a.value !== b.value) : no;
    if (op === K.AmpersandAmpersandToken) {
      if ((a.known && !a.value) || (b.known && !b.value)) return yes(false);
      return a.known && b.known ? yes(b.value) : no;
    }
    if (op === K.BarBarToken) {
      if ((a.known && a.value) || (b.known && b.value)) return yes(true);
      return a.known && b.known ? yes(b.value) : no;
    }
  }
  return no;
}

/** What a component knows of its props where it is used: the literals, the defaults, and what the
 *  caller left out. */
function propsKnown(fn, open) {
  const lits = new Map();
  const pattern = fn.parameters?.[0]?.name;
  if (!open || !pattern || !ts.isObjectBindingPattern(pattern)) return lits;
  if (open.attributes.properties.some(ts.isJsxSpreadAttribute)) return lits;
  const given = new Map(open.attributes.properties.map((a) => [a.name.getText(), a]));
  for (const e of pattern.elements) {
    if (e.dotDotDotToken || !ts.isIdentifier(e.name)) continue;
    const name = (e.propertyName ?? e.name).getText();
    if (name === "children") continue;
    const a = given.get(name);
    let v = { known: true, value: undefined };
    if (a) {
      if (!a.initializer) v.value = true;
      else v = known(ts.isJsxExpression(a.initializer) ? a.initializer.expression : a.initializer, new Map());
    } else if (e.initializer) v = known(e.initializer, new Map());
    if (v.known) lits.set(e.name.text, v.value);
  }
  return lits;
}

/** The names a function's parameters bind. */
function paramNames(fn) {
  const out = [];
  const visit = (name) => {
    if (ts.isIdentifier(name)) out.push(name.text);
    else for (const e of name.elements) if (ts.isBindingElement(e)) visit(e.name);
  };
  for (const p of fn.parameters) visit(p.name);
  return out;
}

const leaves = (s) => {
  const last = ts.isBlock(s) ? s.statements[s.statements.length - 1] : s;
  return Boolean(last) && ts.isReturnStatement(last);
};

/** Reads the components of a program and lists the controls a piece of JSX leads to. */
class Reader {
  constructor(program, keys) {
    this.program = program;
    this.checker = program.getTypeChecker();
    this.keys = keys; // every key of the catalogue with its English text
    this.files = new Map();
  }

  file(name) {
    const known = this.files.get(name);
    if (known) return known;
    const ast = this.program.getSourceFile(name);
    const f = { name, imports: new Map(), decls: new Map() };
    this.files.set(name, f);
    for (const s of ast.statements) {
      if (ts.isImportDeclaration(s) && s.importClause && !s.importClause.isTypeOnly) {
        const from = this.resolve(name, s.moduleSpecifier.text);
        const named = s.importClause.namedBindings;
        if (from && named && ts.isNamedImports(named))
          for (const e of named.elements)
            f.imports.set(e.name.text, { file: from, name: (e.propertyName ?? e.name).text });
      } else if (ts.isExportDeclaration(s) && s.moduleSpecifier && s.exportClause) {
        const from = this.resolve(name, s.moduleSpecifier.text);
        if (from && ts.isNamedExports(s.exportClause))
          for (const e of s.exportClause.elements)
            f.imports.set(e.name.text, { file: from, name: (e.propertyName ?? e.name).text });
      } else if ((ts.isFunctionDeclaration(s) || ts.isClassDeclaration(s)) && s.name) {
        f.decls.set(s.name.text, s);
      } else if (ts.isVariableStatement(s)) {
        for (const d of s.declarationList.declarations)
          if (ts.isIdentifier(d.name) && d.initializer) f.decls.set(d.name.text, d.initializer);
      }
    }
    return f;
  }

  resolve(from, spec) {
    if (!spec.startsWith(".")) return null;
    const base = path.resolve(path.dirname(from), spec);
    for (const p of [`${base}.tsx`, `${base}.ts`, path.join(base, "index.ts")])
      if (fs.existsSync(p)) return p;
    return null;
  }

  /** The declaration a name stands for, through imports and lazily loaded pages. */
  lookup(f, name) {
    const imported = f.imports.get(name);
    if (imported) return this.lookup(this.file(imported.file), imported.name);
    const node = f.decls.get(name);
    if (!node) return null;
    if (ts.isCallExpression(node)) {
      const lazy = this.lazyTarget(f, node);
      if (lazy) return this.lookup(this.file(lazy.file), lazy.name);
      // memo(function …), forwardRef(…)
      const fn = node.arguments.find((a) => ts.isArrowFunction(a) || ts.isFunctionExpression(a));
      if (fn) return { file: f, name, node: fn };
      // memo(ProgramWindowView)
      const inner = node.arguments.find((a) => ts.isIdentifier(a) && /^[A-Z]/.test(a.text) && a.text !== name);
      return (inner && this.lookup(f, inner.text)) || { file: f, name, node };
    }
    return { file: f, name, node };
  }

  /** `lazyPage(async () => (await import("./x")).Page)`, `lazy(() => import("./x").then((m) => …m.Page))` */
  lazyTarget(f, call) {
    let file = null;
    let name = null;
    const visit = (n) => {
      if (ts.isCallExpression(n) && n.expression.kind === ts.SyntaxKind.ImportKeyword)
        file = this.resolve(f.name, n.arguments[0].text);
      if (ts.isPropertyAccessExpression(n) && /^[A-Z]/.test(n.name.text)) name = n.name.text;
      ts.forEachChild(n, visit);
    };
    visit(call);
    return file && name ? { file, name } : null;
  }

  /** The keys of the catalogue that `t(arg)` can mean. */
  keysOfArg(arg, f, env) {
    if (!arg) return [];
    if (ts.isStringLiteralLike(arg)) return this.keys.has(arg.text) ? [arg.text] : [];
    if (ts.isTemplateExpression(arg)) {
      // `inbox.tab.${key}`: for each value the type of `key` allows; a plain string says nothing
      return this.filled(arg).filter((k) => this.keys.has(k));
    }
    if (ts.isParenthesizedExpression(arg) || ts.isAsExpression(arg) || ts.isNonNullExpression(arg))
      return this.keysOfArg(arg.expression, f, env);
    if (ts.isConditionalExpression(arg))
      return [...this.keysOfArg(arg.whenTrue, f, env), ...this.keysOfArg(arg.whenFalse, f, env)];
    if (ts.isIdentifier(arg)) return env.get(arg.text) ?? [];
    // LABEL[x]: every key the table of this file holds
    if (ts.isElementAccessExpression(arg) && ts.isIdentifier(arg.expression)) {
      const table = this.lookup(f, arg.expression.text)?.node;
      return table ? this.literalKeys(table) : [];
    }
    return [];
  }

  /** Every catalogue key written as a string in an object or list. */
  literalKeys(node) {
    const out = [];
    const visit = (n) => {
      if (ts.isStringLiteralLike(n) && this.keys.has(n.text)) out.push(n.text);
      else if (!ts.isFunctionLike(n)) ts.forEachChild(n, visit);
    };
    visit(node);
    return out;
  }

  /** The strings an expression can be, by its type (`"models" | "history"`), or null. */
  values(node) {
    const type = this.checker.getTypeAtLocation(node);
    const parts = type.isUnion() ? type.types : [type];
    // sorted: the order of a union changes with code that has nothing to do with it
    return parts.every((p) => p.isStringLiteral()) ? parts.map((p) => p.value).sort() : null;
  }

  /** What a template says for each value of the names in it; nothing when one is not known. */
  filled(template) {
    // `view${l[0].toUpperCase()}${l.slice(1)}`: the parts of one name go together
    const parts = template.templateSpans.map(({ expression: e }) => {
      const call = ts.isCallExpression(e) && ts.isPropertyAccessExpression(e.expression) ? e.expression : null;
      let of = call && ["toUpperCase", "slice"].includes(call.name.text) ? call.expression : e;
      while (ts.isNonNullExpression(of) || (call && ts.isElementAccessExpression(of))) of = of.expression;
      const text = e.getText();
      const say = (v) =>
        /\[0\]!?\.toUpperCase\(\)$/.test(text) ? (v[0] ?? "").toUpperCase() : /\.slice\(1\)$/.test(text) ? v.slice(1) : v;
      return { name: of.getText(), values: this.values(of), say };
    });
    if (parts.some((p) => !p.values)) return [];
    let cases = [{}];
    for (const p of parts)
      cases = cases.flatMap((c) => (p.name in c ? [c] : p.values.map((v) => ({ ...c, [p.name]: v }))));
    return cases.map(
      (c) => template.head.text + template.templateSpans.map((s, i) => parts[i].say(c[parts[i].name]) + s.literal.text).join(""),
    );
  }

  /** The keys whose text an expression or JSX shows; `texts` on the list says how many texts that
   *  is (one text can have several keys: `${…}` or a condition). */
  shown(node, f, env) {
    const out = [];
    let texts = 0;
    const visit = (n) => {
      if (ts.isCallExpression(n)) {
        const fn = n.expression;
        const name = ts.isIdentifier(fn) ? fn.text : ts.isPropertyAccessExpression(fn) ? fn.name.text : "";
        if (name === "t") {
          out.push(...this.keysOfArg(n.arguments[0], f, env));
          texts += 1;
          return;
        }
        if (ts.isIdentifier(fn) && env.has(name)) out.push(...env.get(name)); // copyLabel("pair")
      }
      if (ts.isConditionalExpression(n)) {
        visit(n.whenTrue);
        visit(n.whenFalse);
        return;
      }
      // the left side of `x && …` is a condition, not a text
      if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) {
        visit(n.right);
        return;
      }
      if (ts.isIdentifier(n)) {
        if (env.has(n.text)) texts += 1;
        out.push(...(env.get(n.text) ?? []));
        return;
      }
      if (ts.isPropertyAccessExpression(n)) {
        // props.label
        if (ts.isIdentifier(n.expression) && n.expression.text === "props") out.push(...(env.get(n.name.text) ?? []));
        return;
      }
      if (ts.isJsxAttributes(n)) return; // an icon's title is not the label
      if (ts.isJsxElement(n) && ["option", "select"].includes(n.openingElement.tagName.getText())) return;
      if (ts.isFunctionLike(n)) return;
      ts.forEachChild(n, visit);
    };
    visit(node);
    return Object.assign(uniq(out), { texts });
  }

  attr(open, name) {
    for (const a of open.attributes.properties)
      if (ts.isJsxAttribute(a) && a.name.getText() === name) return a;
    return null;
  }

  attrKeys(open, name, f, env) {
    const a = this.attr(open, name);
    return a?.initializer ? this.shown(a.initializer, f, env) : [];
  }

  /** The controls `node` leads to, in reading order. */
  controls(node, f) {
    const out = [];
    const entered = new Set();
    const add = (kind, keys, help, section) => {
      if (kind === "section" ? keys.length > MAX_HEADINGS : (keys.texts ?? 1) > MAX_NAMES) return;
      // one hint for all, or one per name (`run.${task}` with `taskHint.${task}`); the title of a
      // toggle that only repeats its names explains nothing
      const says = help.some((h) => keys.includes(h)) ? [] : help;
      keys.forEach((key, i) => {
        if (out.some((c) => c.key === key && c.kind === kind)) return;
        const own = says.length === 1 ? says[0] : says.length === keys.length ? says[i] : undefined;
        out.push({ key, kind, help: own, section });
      });
    };

    // what a helper is called with: `row(t("…"))` names what `row` draws from its parameter
    const bound = (fn, args, file, env, outer) => {
      const inner = new Map(outer);
      for (const name of paramNames(fn)) inner.delete(name);
      fn.parameters.forEach((p, i) => {
        const keys = args[i] && ts.isIdentifier(p.name) && !ts.isFunctionLike(args[i]) ? this.shown(args[i], file, env) : [];
        if (keys.length) inner.set(p.name.text, keys);
      });
      return inner;
    };

    const enter = (target, env, open = null) => {
      if (!target || NOT_ENTERED.has(target.name)) return;
      const lits = propsKnown(target.node, open);
      const sig = `${target.file.name}#${target.name}|${JSON.stringify([[...env], [...lits]])}`;
      if (entered.has(sig)) return;
      entered.add(sig);
      walk(target.node, target.file, env, { section: null, label: [], help: [], lits, htmlFor: this.labelsFor(target.node, target.file, env), entered: target.node, helpers: new Map() });
    };

    const walk = (n, file, env, ctx) => {
      // a parameter hides a text of the same name outside: (label) => <select aria-label={label}/>
      if (ts.isFunctionLike(n) && n !== ctx.entered && paramNames(n).some((p) => env.has(p))) {
        const inner = bound(n, [], file, env, env);
        ts.forEachChild(n, (c) => walk(c, file, inner, ctx));
        return;
      }
      if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name) && n.initializer) {
        // const label = t("…"), used further down
        const init = n.initializer;
        const value = known(init, ctx.lits);
        if (value.known) ctx.lits.set(n.name.text, value.value);
        if (ts.isArrowFunction(init) && this.hasJsx(init.body)) ctx.helpers.set(n.name.text, init);
        if (ts.isArrowFunction(init) && !ts.isBlock(init.body)) {
          // const copyLabel = (x) => t(…)
          const keys = this.shown(init.body, file, env);
          if (keys.length && !this.hasJsx(init.body)) env.set(n.name.text, keys);
        } else if (!ts.isFunctionLike(init) && !ts.isJsxElement(init)) {
          const keys = this.shown(init, file, env);
          if (keys.length) env.set(n.name.text, keys);
          else if (ts.isStringLiteralLike(init) || ts.isConditionalExpression(init)) {
            const lits = this.literalKeys(init);
            if (lits.length) env.set(n.name.text, lits);
          }
        }
      }
      // a part of the page that this use of the component does not show
      if (ts.isBlock(n)) {
        for (const s of n.statements) {
          const cond = ts.isIfStatement(s) ? known(s.expression, ctx.lits) : { known: false };
          if (!cond.known) {
            walk(s, file, env, ctx);
            continue;
          }
          if (!cond.value) {
            if (s.elseStatement) walk(s.elseStatement, file, env, ctx);
            continue;
          }
          walk(s.thenStatement, file, env, ctx);
          if (leaves(s.thenStatement)) return;
        }
        return;
      }
      if (ts.isConditionalExpression(n)) {
        const cond = known(n.condition, ctx.lits);
        walk(n.condition, file, env, ctx);
        if (!cond.known || cond.value) walk(n.whenTrue, file, env, { ...ctx });
        if (!cond.known || !cond.value) walk(n.whenFalse, file, env, { ...ctx });
        return;
      }
      if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) {
        const cond = known(n.left, ctx.lits);
        walk(n.left, file, env, ctx);
        if (!cond.known || cond.value) walk(n.right, file, env, { ...ctx });
        return;
      }
      // an entry of a menu or of the palette: { label: t("…"), onSelect: () => … }
      if (ts.isObjectLiteralExpression(n)) {
        const label = n.properties.find((p) => ts.isPropertyAssignment(p) && p.name.getText() === "label");
        const acts = n.properties.some((p) => p.name && /^(on[A-Z]\w*|run)$/.test(p.name.getText()));
        if (label && acts) add("button", this.shown(label.initializer, file, env), [], ctx.section);
      }
      // a helper of the file that draws a part: {row(x)}
      if (ts.isCallExpression(n) && ts.isIdentifier(n.expression)) {
        const helper = ctx.helpers.get(n.expression.text);
        const target = helper ? null : this.lookup(file, n.expression.text);
        const draws = target && ts.isFunctionLike(target.node);
        if (draws && (target.file.name.endsWith(".tsx") || /^use[A-Z]/.test(target.name)))
          enter(target, bound(target.node, n.arguments, file, env, new Map()));
        // one declared in the component sees the texts around it too
        if (helper && !ctx.calling?.includes(helper))
          ts.forEachChild(helper, (c) => walk(c, file, bound(helper, n.arguments, file, env, env), { ...ctx, calling: [...(ctx.calling ?? []), helper] }));
      }
      if (ts.isJsxElement(n) || ts.isJsxSelfClosingElement(n)) {
        element(n, file, env, ctx);
        return;
      }
      ts.forEachChild(n, (c) => walk(c, file, env, ctx));
    };

    const element = (n, file, env, ctx) => {
      const open = ts.isJsxElement(n) ? n.openingElement : n;
      const children = ts.isJsxElement(n) ? n.children : [];
      const tag = open.tagName.getText();
      const text = () => {
        const parts = children.map((c) => this.shown(c, file, env));
        return Object.assign(uniq(parts.flat()), { texts: parts.reduce((sum, p) => sum + p.texts, 0) });
      };

      if (/^[A-Z]\w*$/.test(tag)) {
        const target = this.lookup(file, tag);
        if (target && !NOT_ENTERED.has(target.name)) {
          const props = new Map();
          for (const a of open.attributes.properties) {
            if (!ts.isJsxAttribute(a) || !a.initializer) continue;
            const keys = ts.isStringLiteralLike(a.initializer)
              ? this.keysOfArg(a.initializer, file, env)
              : this.shown(a.initializer, file, env);
            if (keys.length) props.set(a.name.getText(), keys);
          }
          const inner = text();
          if (inner.length) props.set("children", inner);
          enter(target, props, open);
          // what the component wraps is named by it: <Field label={t("…")}><input/></Field>
          const label = LABEL_PROPS.flatMap((p) => props.get(p) ?? []);
          const help = HELP_PROPS.flatMap((p) => props.get(p) ?? []);
          ctx = { ...ctx, label: label.length ? label : ctx.label, help: help.length ? help : ctx.help };
        }
        for (const a of open.attributes.properties) walk(a, file, env, ctx);
        const scope = { ...ctx };
        for (const c of children) walk(c, file, env, scope);
        return;
      }

      if (HEADINGS.has(tag)) {
        // "on {{node}}" names no place
        const keys = [...text()].filter((k) => this.keys.get(k).replace(/{{.*?}}/g, "").trim().length > 2);
        if (keys.length && keys.length <= MAX_HEADINGS) {
          ctx.section = keys[0];
          add("section", keys, [], null);
        }
      } else if (CONTROLS[tag]) {
        const role = this.attr(open, "role")?.initializer;
        const type = this.attr(open, "type")?.initializer;
        let kind = CONTROLS[tag];
        if (role && ts.isStringLiteral(role) && role.text === "tab") kind = "tab";
        if (tag === "input" && type && ts.isStringLiteral(type)) {
          if (type.text === "hidden") return;
          if (type.text === "checkbox" || type.text === "radio") kind = "switch";
        }
        const id = this.attr(open, "id")?.initializer?.getText();
        const title = this.attrKeys(open, "title", file, env);
        const own = tag === "input" || tag === "select" || tag === "textarea" ? [] : text();
        const names = [
          own,
          this.attrKeys(open, "aria-label", file, env),
          (id && ctx.htmlFor.get(id)) || [],
          tag === "input" || tag === "select" || tag === "textarea" ? ctx.label : [],
          this.attrKeys(open, "placeholder", file, env),
          title,
        ].find((k) => k.length && (k !== title || !own.length));
        const help = title.length ? title : names === ctx.label ? ctx.help : [];
        if (names) add(kind, names, help, kind === "section" ? null : ctx.section);
        if (tag === "summary" && own.length && own.length <= MAX_HEADINGS) ctx.section = own[0];
      }
      const inner = tag === "label" ? { ...ctx, label: text().length ? text() : ctx.label } : tag === "button" || tag === "a" ? { ...ctx } : ctx;
      for (const a of open.attributes.properties) walk(a, file, env, ctx);
      const scoped = ["section", "details", "article", "fieldset", "dialog", "li"].includes(tag) ? { ...inner } : inner;
      for (const c of children) walk(c, file, env, scoped);
    };

    walk(node, f, new Map(), { section: null, label: [], help: [], lits: new Map(), htmlFor: this.labelsFor(node, f, new Map()), helpers: new Map() });
    return out;
  }

  hasJsx(node) {
    let found = false;
    const visit = (n) => {
      if (ts.isJsxElement(n) || ts.isJsxSelfClosingElement(n)) found = true;
      else if (!found) ts.forEachChild(n, visit);
    };
    visit(node);
    return found;
  }

  /** `<label htmlFor={id}>` of a component, by the text of the id. */
  labelsFor(node, f, env) {
    const out = new Map();
    const visit = (n) => {
      if (ts.isJsxElement(n) && n.openingElement.tagName.getText() === "label") {
        const id = this.attr(n.openingElement, "htmlFor")?.initializer?.getText();
        const keys = id ? uniq(n.children.flatMap((c) => this.shown(c, f, env))) : [];
        if (keys.length) out.set(id, keys);
      }
      ts.forEachChild(n, visit);
    };
    visit(node);
    return out;
  }
}

/** The JSX of each module in `renderModule` (render.tsx), and the pages in it where it has some. */
function drawn(reader, renderFile) {
  const f = reader.file(renderFile);
  const fn = f.decls.get("renderModule");
  const out = new Map();
  const visit = (n) => {
    if (ts.isCaseClause(n) && ts.isStringLiteral(n.expression)) {
      const tabs = [];
      const find = (x) => {
        if (ts.isObjectLiteralExpression(x)) {
          const prop = (name) => x.properties.find((p) => ts.isPropertyAssignment(p) && p.name.getText() === name)?.initializer;
          if (prop("key") && prop("module") && prop("render")) {
            tabs.push({ key: prop("key").text, module: prop("module").text, node: prop("render") });
            return;
          }
        }
        ts.forEachChild(x, find);
      };
      // what is not a page of its own: the frame around them
      const nodes = [];
      for (const s of n.statements.flatMap((x) => (ts.isBlock(x) ? [...x.statements] : [x]))) {
        const before = tabs.length;
        find(s);
        if (tabs.length === before) nodes.push(s);
      }
      out.set(n.expression.text, { file: f, nodes, tabs });
    }
    ts.forEachChild(n, visit);
  };
  visit(fn);
  return out;
}

/** The hint of a label, by the names the catalogue uses for it. */
function helpKey(key, keys) {
  const base = key.replace(/\.label$/, "");
  return [...(base === key ? [] : [`${base}.hint`, `${base}.help`]), `${key}Hint`, `${key}Help`, `${key}_hint`, `${key}_help`].find((k) => keys.has(k));
}

/** The map, from the source (`src`) and the data of the web build. */
export function buildGuiMap({ src, en, de, modules, moduleHref, homeOf, resolveHome, settings }) {
  const enText = flatten(en);
  const deText = flatten(de);
  const keys = enText;
  const { config } = ts.readConfigFile(path.join(src, "../tsconfig.json"), ts.sys.readFile);
  const { options } = ts.parseJsonConfigFileContent(config, ts.sys, path.join(src, ".."));
  const roots = ["layout/modules/render.tsx", "webshell/WebShell.tsx", "desktop/Desktop.tsx"].map((f) => path.join(src, f));
  const reader = new Reader(ts.createProgram(roots, options), keys);
  const texts = (key) => ({ en: enText.get(key), de: deText.get(key) });

  const entry = (c, tab) => {
    const help = c.help ?? helpKey(c.key, keys);
    return {
      key: c.key,
      kind: c.kind,
      ...texts(c.key),
      ...(tab ? { tab } : {}),
      ...(c.section && c.section !== c.key ? { section: c.section } : {}),
      ...(help ? { help: texts(help) } : {}),
    };
  };
  const render = drawn(reader, path.join(src, "layout/modules/render.tsx"));

  // what every page shows around the views: the two shells
  const views = [
    ["shell.nav", "settingsApp.shellNav", "webshell/WebShell.tsx", "WebShell"],
    ["shell.windows", "settingsApp.shellWindows", "desktop/Desktop.tsx", "Desktop"],
  ].map(([id, titleKey, file, name]) => {
    const f = reader.file(path.join(src, file));
    return {
      id,
      ...texts(titleKey),
      admin: false,
      link: null,
      controls: reader.controls(f.decls.get(name), f).map((c) => entry(c)),
    };
  });

  for (const m of modules) {
    const spec = render.get(m.id);
    if (!spec) throw new Error(`${m.id} is not drawn in render.tsx`);
    const home = m.needsProps ? null : resolveHome(moduleHref(m.id));
    if (home && home.module !== m.id) continue; // a tab or a section of that view: listed there
    // the sections of Settings that are pages of their own (render.tsx, settings/registry.ts)
    const tabs = spec.tabs.map((x) => {
      const says = settings.find((s) => (s.module || s.needs) && s.section === x.key);
      if (!says) throw new Error(`${m.id}: the page ${x.key} is not in settings/registry.ts`);
      return {
        key: x.key,
        module: x.module,
        // the part of a section that everyone has goes by its own name
        ...texts(says.needs ? `settingsApp.item.${says.id}` : `settingsApp.section.${x.key}`),
        link: moduleHref(m.id, x.key),
        ...(modules.find((y) => y.id === x.module).admin ? { admin: true } : {}),
        words: says.words,
      };
    });
    const found = [
      ...spec.nodes.flatMap((n) => reader.controls(n, spec.file).map((c) => entry(c))),
      ...spec.tabs.flatMap((x) => reader.controls(x.node, spec.file).map((c) => entry(c, x.key))),
    ];
    if (m.id === "page.settings")
      found.unshift(
        ...settings.filter((s) => !s.module && !s.needs).map((s) => ({
          key: `settingsApp.item.${s.id}`,
          kind: "setting",
          ...texts(`settingsApp.item.${s.id}`),
          section: `settingsApp.section.${s.section}`,
          link: moduleHref(m.id, s.section),
          words: s.words,
        })),
      );
    // the hub sends the parameters by name; what each does is in the catalogue
    if (m.id === "page.settings")
      for (const key of keys.keys()) {
        const name = /^params\.text\.([^.]+)$/.exec(key)?.[1];
        if (name) found.push({ key, kind: "parameter", en: name, de: name, tab: "parameters", help: texts(key) });
      }
    views.push({
      id: m.id,
      ...texts(m.titleKey),
      admin: m.admin,
      ...(m.needs ? { needs: m.needs } : {}),
      link: m.needsProps ? null : moduleHref(m.id),
      ...(homeOf[m.id] ? { from: homeOf[m.id] } : {}),
      ...(tabs.length ? { tabs } : {}),
      controls: found,
    });
  }
  // the names of the areas: which view is in which is the hub's (ui/seeds.py), it joins the two
  const areas = Object.fromEntries([...keys.keys()].filter((k) => /^workspace\.[^.]+$/.test(k)).map((k) => [k, texts(k)]));
  return { areas, views };
}

/** The file: one line per control, so that a change shows as one line. */
export function renderGuiMap({ areas, views }) {
  const line = (x) => JSON.stringify(x);
  const list = (name, items) => (items.length ? `,\n      "${name}": [\n${items.map((c) => `        ${line(c)}`).join(",\n")}\n      ]` : "");
  const body = views.map(({ tabs = [], controls, ...head }) => {
    const fields = Object.entries(head).map(([k, v]) => `      ${line(k)}: ${line(v)}`).join(",\n");
    return `    {\n${fields}${list("tabs", tabs)}${list("controls", controls)}\n    }`;
  });
  return `{\n  "description": "Generated from the web source by web/scripts/gui-map.mjs (npm run gui-map); do not edit or merge by hand, run it again. Every view of the GUI with its controls, their names in both languages, what they do and the address of the view.",\n  "v": 1,\n  "areas": {\n${Object.entries(areas).map(([k, v]) => `    ${line(k)}: ${line(v)}`).join(",\n")}\n  },\n  "views": [\n${body.join(",\n")}\n  ]\n}\n`;
}
