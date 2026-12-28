import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";

import { getErrorMessage } from "@/api/errors";
import { ErrorAlert } from "@/components/common/ErrorAlert";
import { Spinner } from "@/components/common/Spinner";
import { useClassroomContext } from "@/features/classrooms/context";
import { studyApi } from "@/features/study/api";
import { DocumentAssistantPanel } from "@/features/study/components/DocumentAssistantPanel";
import { AskCard, StudyPanel } from "@/features/study/components/StudyPanel";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";

const ALL = "__all__";

/** /classes/:classroomId/study — summaries and Q&A over the class documents. */
export function StudyPage() {
  const { classroom } = useClassroomContext();
  useDocumentTitle(`${classroom.name} · Study`);
  const [selected, setSelected] = useState<string>(ALL);
  const groupId = useId();

  const sources = useQuery({
    queryKey: ["study", "sources", classroom.id],
    queryFn: () => studyApi.sources(classroom.id),
  });

  if (sources.isPending) return <Spinner label="Loading class documents…" />;
  if (sources.error)
    return <ErrorAlert message={getErrorMessage(sources.error)} />;

  const list = sources.data ?? [];
  const current = list.find((s) => s.file_id === selected);

  return (
    <div className="space-y-10">
      <DocumentAssistantPanel classroomId={classroom.id} />
      <section aria-labelledby="detailed-study-title" className="space-y-4">
        <h2 id="detailed-study-title" className="text-lg font-semibold">
          Detailed summaries and exam notes
        </h2>
        <div className="grid gap-6 lg:grid-cols-[18rem_1fr]">
          <fieldset className="space-y-2">
            <legend id={groupId} className="mb-2 text-lg font-semibold">
              Study from
            </legend>
            {list.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No readable documents yet. When your teacher posts PDF, Word,
                PowerPoint or text files, they appear here. You can still ask
                general questions.
              </p>
            ) : null}
            <ul className="space-y-1">
              {[
                {
                  file_id: ALL,
                  title: "All class documents",
                  name: `${list.length} documents`,
                },
                ...list,
              ].map((s) => (
                <li key={s.file_id}>
                  <label className="flex cursor-pointer items-start gap-2 rounded-md border p-2 text-sm has-[:checked]:border-primary has-[:checked]:bg-primary/5">
                    <input
                      type="radio"
                      name="study-source"
                      className="mt-1"
                      checked={selected === s.file_id}
                      onChange={() => setSelected(s.file_id)}
                    />
                    <span>
                      <span className="block font-medium">{s.title}</span>
                      <span className="block break-all text-xs text-muted-foreground">
                        {s.name}
                      </span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>

          <div>
            {current ? (
              <StudyPanel
                key={current.file_id}
                fileId={current.file_id}
                title={current.title}
              />
            ) : (
              <section aria-label="Study assistant" className="space-y-4">
                <h2 className="text-lg font-semibold">Study assistant</h2>
                <p className="text-sm text-muted-foreground">
                  Choose a document on the left to get a summary or exam notes.
                  Questions asked here are answered from all documents of{" "}
                  {classroom.name}.
                </p>
                <AskCard
                  classroomId={classroom.id}
                  scopeLabel={`all documents of ${classroom.name}`}
                />
              </section>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
