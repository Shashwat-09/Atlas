package app.buddy;

import android.view.View;
import android.widget.TextView;

/** The black screen with Atlas's eyes: "Connecting…" or "Can't reach your laptop" + Retry. */
final class StatusPanel {
    private final View root;
    private final View progress;
    private final TextView title;
    private final View body;
    private final View retry;
    private boolean offline;

    StatusPanel(View root, Runnable onRetry) {
        this.root = root;
        progress = root.findViewById(R.id.progress);
        title = root.findViewById(R.id.status_title);
        body = root.findViewById(R.id.status_body);
        retry = root.findViewById(R.id.retry);
        retry.setOnClickListener(v -> onRetry.run());
    }

    void showChecking() {
        offline = false;
        root.setVisibility(View.VISIBLE);
        progress.setVisibility(View.VISIBLE);
        title.setText(R.string.checking);
        body.setVisibility(View.GONE);
        retry.setVisibility(View.GONE);
    }

    void showOffline() {
        offline = true;
        root.setVisibility(View.VISIBLE);
        progress.setVisibility(View.GONE);
        title.setText(R.string.offline_title);
        body.setVisibility(View.VISIBLE);
        retry.setVisibility(View.VISIBLE);
    }

    void hide() {
        offline = false;
        root.setVisibility(View.GONE);
    }

    boolean isOffline() {
        return offline;
    }
}
