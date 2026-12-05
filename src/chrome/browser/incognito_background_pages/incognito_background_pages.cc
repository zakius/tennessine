// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "chrome/browser/incognito_background_pages/incognito_background_pages.h"

#include "base/functional/bind.h"
#include "base/location.h"
#include "base/memory/weak_ptr.h"
#include "base/no_destructor.h"
#include "base/one_shot_event.h"
#include "base/scoped_multi_source_observation.h"
#include "base/scoped_observation.h"
#include "chrome/browser/browser_process.h"
#include "chrome/browser/profiles/profile.h"
#include "chrome/browser/profiles/profile_manager.h"
#include "chrome/browser/profiles/profile_manager_observer.h"
#include "chrome/browser/profiles/profile_observer.h"
#include "extensions/browser/extension_system.h"
#include "extensions/browser/process_manager.h"
#include "extensions/browser/process_manager_factory.h"

namespace incognito_background_pages {

namespace {

void CreateBackgroundPages(base::WeakPtr<Profile> profile) {
  if (!profile) {
    return;
  }
  if (extensions::ProcessManager* manager =
          extensions::ProcessManager::Get(profile.get())) {
    manager->MaybeCreateStartupBackgroundHosts();
  }
}

class IncognitoBackgroundPages : public ProfileManagerObserver,
                                 public ProfileObserver {
 public:
  explicit IncognitoBackgroundPages(ProfileManager* profile_manager) {
    profile_manager_observation_.Observe(profile_manager);
  }

  // ProfileManagerObserver:
  void OnProfileAdded(Profile* profile) override {
    profiles_.AddObservation(profile);
  }

  void OnProfileManagerDestroying() override {
    profile_manager_observation_.Reset();
  }

  // ProfileObserver:
  void OnOffTheRecordProfileCreated(Profile* off_the_record) override {
    if (!off_the_record->IsIncognitoProfile()) {
      return;
    }
    profiles_.AddObservation(off_the_record);
    // Once the extensions have loaded, which a regular profile's
    // ProcessManager waits for too.
    extensions::ExtensionSystem::Get(off_the_record)
        ->ready()
        .Post(FROM_HERE, base::BindOnce(&CreateBackgroundPages,
                                        off_the_record->GetWeakPtr()));
  }

  void OnProfileWillBeDestroyed(Profile* profile) override {
    profiles_.RemoveObservation(profile);
    if (!profile->IsOffTheRecord()) {
      return;
    }
    // Now, while the profile is whole: otherwise they close as it is destroyed
    // (crbug.com/40952676).
    if (extensions::ProcessManager* manager =
            extensions::ProcessManagerFactory::GetForBrowserContextIfExists(
                profile)) {
      manager->CloseBackgroundHosts();
    }
  }

 private:
  base::ScopedObservation<ProfileManager, ProfileManagerObserver>
      profile_manager_observation_{this};
  base::ScopedMultiSourceObservation<Profile, ProfileObserver> profiles_{this};
};

}  // namespace

void Start() {
  static base::NoDestructor<IncognitoBackgroundPages> pages(
      g_browser_process->profile_manager());
}

}  // namespace incognito_background_pages
