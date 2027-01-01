import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  IMAGE_KEYS,
  LIMIT_KEYS,
  NETWORK_KEYS,
  type WorkshopForm,
} from "./workshopConfigModel";

/** The settings of a dev node: where the copies live and how tests run (instead of GPU values). */
export function WorkshopFields({
  form,
  update,
}: {
  form: WorkshopForm;
  update: (patch: Partial<WorkshopForm>) => void;
}) {
  const { t } = useTranslation();

  function textField(
    label: string,
    info: string,
    value: string,
    onChange: (value: string) => void,
    props: { type?: string; placeholder?: string } = {},
  ) {
    return (
      <Field label={label} info={info}>
        <input
          aria-label={label}
          type={props.type ?? "text"}
          min={props.type === "number" ? 0 : undefined}
          placeholder={props.placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      </Field>
    );
  }

  return (
    <>
      <fieldset className="node-config-section">
        <legend>{t("workshopConfig.copies")}</legend>
        {textField(t("workshopConfig.dir"), t("workshopConfig.dirInfo"), form.dir, (dir) =>
          update({ dir }),
        )}
        <Field label={t("workshopConfig.hosts")} info={t("workshopConfig.hostsInfo")}>
          <textarea
            aria-label={t("workshopConfig.hosts")}
            rows={3}
            spellCheck={false}
            placeholder="github.com"
            value={form.hosts}
            onChange={(e) => update({ hosts: e.target.value })}
          />
        </Field>
        {textField(
          t("workshopConfig.maxRepo"),
          t("workshopConfig.maxRepoInfo"),
          form.maxRepoMb,
          (maxRepoMb) => update({ maxRepoMb }),
          { type: "number", placeholder: "500" },
        )}
      </fieldset>

      <fieldset className="node-config-section">
        <legend>{t("workshopConfig.tests")}</legend>
        <Field label={t("workshopConfig.runner")} info={t("workshopConfig.runnerInfo")}>
          <select
            aria-label={t("workshopConfig.runner")}
            value={form.runnerType}
            onChange={(e) => update({ runnerType: e.target.value as WorkshopForm["runnerType"] })}
          >
            <option value="none">{t("workshopConfig.runnerNone")}</option>
            <option value="docker">{t("workshopConfig.runnerDocker")}</option>
          </select>
        </Field>
        {form.runnerType === "docker" && (
          <>
            {textField(
              t("workshopConfig.dockerHost"),
              t("workshopConfig.dockerHostInfo"),
              form.dockerHost,
              (dockerHost) => update({ dockerHost }),
              { placeholder: "unix:///run/user/1000/docker.sock" },
            )}
            {textField(
              t("workshopConfig.hostDir"),
              t("workshopConfig.hostDirInfo"),
              form.hostDir,
              (hostDir) => update({ hostDir }),
            )}
            <Field label={t("workshopConfig.images")} info={t("workshopConfig.imagesInfo")}>
              <div className="node-config-list">
                {IMAGE_KEYS.map((key) => (
                  <label className="node-config-row" key={key}>
                    <code>{key}</code>
                    <input
                      type="text"
                      value={form.images[key] ?? ""}
                      onChange={(e) =>
                        update({ images: { ...form.images, [key]: e.target.value } })
                      }
                    />
                  </label>
                ))}
              </div>
            </Field>
            {textField(
              t("workshopConfig.network"),
              t("workshopConfig.networkInfo"),
              form.network,
              (network) => update({ network }),
            )}
            <Field
              label={t("workshopConfig.networkTemplates")}
              info={t("workshopConfig.networkTemplatesInfo")}
            >
              <div className="node-config-row">
                {NETWORK_KEYS.map((key) => (
                  <label key={key}>
                    <input
                      type="checkbox"
                      checked={form.networkTemplates.includes(key)}
                      onChange={(e) =>
                        update({
                          networkTemplates: e.target.checked
                            ? [...form.networkTemplates, key]
                            : form.networkTemplates.filter((k) => k !== key),
                        })
                      }
                    />{" "}
                    <code>{key}</code>
                  </label>
                ))}
              </div>
            </Field>
            {LIMIT_KEYS.map((key) => (
              <div key={key}>
                {textField(
                  t(`workshopConfig.limit.${key}`),
                  t(`workshopConfig.limit.${key}_info`),
                  form.limits[key],
                  (value) => update({ limits: { ...form.limits, [key]: value } }),
                  { type: "number", placeholder: t("nodeConfig.auto") },
                )}
              </div>
            ))}
          </>
        )}
      </fieldset>
    </>
  );
}

function Field({ label, info, children }: { label: string; info: string; children: ReactNode }) {
  return (
    <div className="node-config-field">
      <div className="node-config-label">{label}</div>
      {children}
      <p className="muted small">{info}</p>
    </div>
  );
}
