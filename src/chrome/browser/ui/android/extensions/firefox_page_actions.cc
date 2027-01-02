// Copyright 2027 The tennessine Authors
// SPDX-License-Identifier: GPL-3.0-only

#include <memory>
#include <set>
#include <utility>
#include <vector>

#include "base/android/jni_string.h"
#include "base/functional/bind.h"
#include "base/functional/callback_helpers.h"
#include "base/memory/raw_ptr.h"
#include "chrome/browser/extensions/extension_action_dispatcher.h"
#include "chrome/browser/extensions/extension_action_runner.h"
#include "chrome/browser/extensions/extension_view_host.h"
#include "chrome/browser/extensions/extension_view_host_factory.h"
#include "chrome/browser/extensions/firefox_page_action_buttons.h"
#include "chrome/browser/profiles/profile.h"
#include "chrome/browser/ui/android/extensions/extension_action_popup_contents.h"
#include "chrome/browser/ui/browser_window/public/browser_window_interface.h"
#include "components/sessions/content/session_tab_helper.h"
#include "content/public/browser/web_contents.h"
#include "extensions/browser/extension_action.h"
#include "extensions/browser/extension_action_icon_factory.h"
#include "extensions/browser/extension_registry.h"
#include "extensions/browser/extension_util.h"
#include "extensions/common/extension.h"
#include "third_party/jni_zero/jni_zero.h"
#include "ui/gfx/android/java_bitmap.h"
#include "ui/gfx/image/image.h"
#include "ui/gfx/image/image_skia.h"
#include "ui/gfx/image/image_skia_rep.h"

namespace extensions {

// Owned by the toolbar of one Android window. Its current tab comes from
// the activity, which can switch between regular and incognito tab models.
class FirefoxPageActions : public FirefoxPageActionButtons,
                           public ExtensionActionIconFactory::Observer {
 public:
  FirefoxPageActions(BrowserWindowInterface* browser,
                     const jni_zero::JavaRef<jobject>& view)
      : browser_(browser),
        view_(view),
        buttons_(browser->GetUnownedUserDataHost(), *this) {}

  void Rebuild();
  bool HasAction(const ExtensionId& id) const { return actions_.contains(id); }
  int Update(float scale);
  void Click(const ExtensionId& id);
  bool RunPageAction(const Extension& extension) override;
  void OnIconUpdated() override;

 private:
  const raw_ptr<BrowserWindowInterface> browser_;
  const jni_zero::ScopedJavaGlobalRef<jobject> view_;
  ui::ScopedUnownedUserData<FirefoxPageActionButtons> buttons_;
  std::set<ExtensionId> actions_;
  std::vector<std::unique_ptr<ExtensionActionIconFactory>> icons_;
};

}  // namespace extensions

#include "chrome/browser/ui/android/extensions/jni_headers/FirefoxPageActions_jni.h"

using base::android::AttachCurrentThread;

namespace extensions {

namespace {

ExtensionAction* PageAction(content::BrowserContext* context,
                            const Extension& extension) {
  if (context->IsOffTheRecord() &&
      !util::IsIncognitoEnabled(extension.id(), context)) {
    return nullptr;
  }
  return FirefoxPageActionFor(context, extension);
}

// The grant can finish after the tab closes or the add-on is unloaded.
void DispatchClick(base::WeakPtr<content::WebContents> contents,
                   const ExtensionId& id) {
  if (!contents) {
    return;
  }
  auto* context = contents->GetBrowserContext();
  const Extension* extension =
      ExtensionRegistry::Get(context)->enabled_extensions().GetByID(id);
  if (extension) {
    if (auto* action = PageAction(context, *extension)) {
      ExtensionActionDispatcher::Get(context)->DispatchExtensionActionClicked(
          *action, contents.get(), extension);
    }
  }
}

}  // namespace

void FirefoxPageActions::Rebuild() {
  actions_.clear();
  auto* profile = browser_->GetProfile();
  for (const auto& extension :
       ExtensionRegistry::Get(profile)->enabled_extensions()) {
    if (FirefoxPageActionFor(profile, *extension)) {
      actions_.insert(extension->id());
    }
  }
}

int FirefoxPageActions::Update(float scale) {
  icons_.clear();
  JNIEnv* env = AttachCurrentThread();
  auto* contents = Java_FirefoxPageActions_currentContents(env, view_);
  if (!contents || actions_.empty()) {
    return 0;
  }
  auto* context = contents->GetBrowserContext();
  const int tab_id = sessions::SessionTabHelper::IdForTab(contents).id();
  const auto& enabled = ExtensionRegistry::Get(context)->enabled_extensions();
  int count = 0;
  for (const auto& id : actions_) {
    const Extension* extension = enabled.GetByID(id);
    auto* action = extension ? PageAction(context, *extension) : nullptr;
    if (!action || !action->GetIsVisible(tab_id)) {
      continue;
    }
    // Keep observing the manifest icon while it loads asynchronously.
    icons_.push_back(std::make_unique<ExtensionActionIconFactory>(
        extension, action, this));
    gfx::Image icon = icons_.back()->GetIcon(tab_id);
    const std::string title = action->GetTitle(tab_id);
    Java_FirefoxPageActions_setButton(
        env, view_, count++, id, title.empty() ? extension->name() : title,
        icon.AsImageSkia().GetRepresentation(scale).GetBitmap());
  }
  return count;
}

void FirefoxPageActions::OnIconUpdated() {
  Java_FirefoxPageActions_scheduleUpdate(AttachCurrentThread(), view_);
}

void FirefoxPageActions::Click(const ExtensionId& id) {
  const Extension* extension = ExtensionRegistry::Get(browser_->GetProfile())
                                   ->enabled_extensions()
                                   .GetByID(id);
  if (extension) {
    RunPageAction(*extension);
  }
}

bool FirefoxPageActions::RunPageAction(const Extension& extension) {
  JNIEnv* env = AttachCurrentThread();
  auto* contents = Java_FirefoxPageActions_currentContents(env, view_);
  if (!contents || !HasAction(extension.id())) {
    return false;
  }
  auto* action = PageAction(contents->GetBrowserContext(), extension);
  auto* runner = ExtensionActionRunner::GetForWebContents(contents);
  if (!action || !runner) {
    return false;
  }
  const int tab_id = sessions::SessionTabHelper::IdForTab(contents).id();
  if (!action->GetIsVisible(tab_id)) {
    return true;
  }

  // RunAction() would run the toolbar action of a two-action add-on.
  // Grant activeTab through the same runner, then dispatch the page action.
  if (!action->HasPopup(tab_id)) {
    runner->GrantTabPermissions(
        {&extension},
        base::BindOnce(&DispatchClick, contents->GetWeakPtr(), extension.id()));
    return true;
  }
  runner->GrantTabPermissions({&extension}, base::DoNothing());
  auto host = ExtensionViewHostFactory::CreatePopupHost(
      extension, action->GetPopupUrl(tab_id), browser_);
  if (!host) {
    return false;
  }
  Java_FirefoxPageActions_showPopup(
      env, view_, extension.id(),
      ExtensionActionPopupContents::Create(std::move(host), false));
  return true;
}

static jni_zero::JniUniquePtr<FirefoxPageActions> JNI_FirefoxPageActions_Init(
    JNIEnv* env,
    const jni_zero::JavaRef<jobject>& view,
    BrowserWindowInterface* browser) {
  return jni_zero::MakeUnique<FirefoxPageActions>(browser, view);
}

}  // namespace extensions

DEFINE_JNI(FirefoxPageActions)
