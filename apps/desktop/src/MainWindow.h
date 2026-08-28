#pragma once

#include "DesktopJobScheduler.h"

#include <QMainWindow>
#include <QSize>
#include <QStringList>

#include <atomic>
#include <functional>

class DocumentWidget;
class LocalState;
class Preferences;
class QDragEnterEvent;
class QDropEvent;
class QEvent;
class QMenu;
class QResizeEvent;
class QShortcut;
class QTabWidget;
class QTimer;
class QUndoGroup;
struct QpdfResult;
class MainWindowTest;

class MainWindow final : public QMainWindow {
    Q_OBJECT

public:
    explicit MainWindow(
        LocalState& localState,
        Preferences& preferences,
        QWidget* parent = nullptr);
    void openFiles(const QStringList& paths);

protected:
    void changeEvent(QEvent* event) override;
    void closeEvent(QCloseEvent* event) override;
    void dragEnterEvent(QDragEnterEvent* event) override;
    void dropEvent(QDropEvent* event) override;
    void resizeEvent(QResizeEvent* event) override;

private:
    friend class MainWindowTest;

    void buildMenus();
    void ensureWelcomeTab();
    void openFileDialog();
    void openPdf(const QString& path);
    void closeTab(int index);
    void updateDocumentState(DocumentWidget& document);
    void rebuildRecentMenu();
    void mergeDocuments();
    void extractPages();
    void deletePages();
    void rotatePages();
    void setOrganizerActionsEnabled(bool enabled);
    [[nodiscard]] QpdfResult runOrganizerTask(
        const QString& title,
        std::function<QpdfResult(const std::atomic_bool*)> operation);
    void finishOrganizerTask(
        const QString& outputPath,
        const QpdfResult& result,
        const QString& failureTitle);
    void togglePresentationMode();
    void restorePresentationWindowState();
    void settlePresentationWindowState();
    [[nodiscard]] DocumentWidget* currentDocument() const;
    [[nodiscard]] QString chooseOutputPath(const QString& suggestedName) const;

    LocalState& localState_;
    Preferences& preferences_;
    DesktopJobScheduler jobScheduler_;
    bool organizerJobActive_ = false;
    bool presentationMode_ = false;
    QSize presentationWindowSize_;
    bool presentationWasMaximized_ = false;
    bool presentationRestorePending_ = false;
    int presentationRestoreChecks_ = 0;
    QUndoGroup* undoGroup_;
    QShortcut* presentationShortcut_;
    QShortcut* exitPresentationShortcut_;
    QTimer* presentationRestoreTimer_;
    QTabWidget* tabs_;
    QMenu* recentMenu_;
    QMenu* organizeMenu_;
};
